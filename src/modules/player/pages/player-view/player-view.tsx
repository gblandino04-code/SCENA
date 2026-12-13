import {
  type FormEvent,
  type PointerEvent as ReactPointerEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useQueryClient } from '@tanstack/react-query';
import Hls from 'hls.js';
import {
  Bell,
  BellRing,
  Bookmark,
  Cast,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  CornerDownRight,
  Download,
  BadgeCheck,
  ExternalLink,
  FastForward,
  Film,
  FolderOpen,
  Gamepad2,
  RectangleHorizontal,
  Star,
  Music,
  Maximize,
  Maximize2,
  MessageSquare,
  Minimize,
  Pause,
  PictureInPicture2,
  Play,
  Radio,
  RotateCcw,
  RotateCw,
  Scissors,
  Send,
  Share2,
  ShieldCheck,
  SkipForward,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  Users,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { bookmarkKeys, useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { useSettings } from '@/modules/settings/hooks/useSettings';
import { TwitchChatPanel, useTwitchFavorites, useTwitchFollowed, useTwitchMutations } from '@/modules/twitch';
import {
  YouTubeAuthModal,
  useYouTubeComments,
  useYouTubeMutations,
  useYouTubeVideoEngagement,
} from '@/modules/youtube';
import {
  WatchPartyBar,
  subscribeWatchPartyRemoteEvent,
  useWatchPartyActions,
  useWatchPartyState,
} from '@/modules/watch-party';
import { ScenaApiException, scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { MediaCard } from '@/shared/components/MediaCard';
import { watchHistoryKeys } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type {
  ICastMediaPayload,
  ICastSession,
  ISkipSegment,
  ISportMatchDetails,
  ITwitchClipResult,
  IYouTubeComment,
  IYouTubeDownloadOptionsResponse,
  IYouTubeDownloadProgress,
  YouTubeRating,
} from '@/shared/types/scena.types';
import { formatDuration, getSourceLabel } from '@/shared/utils/format';
import { isElectronDesktop, setNativeFullscreen, setNativeKeepScreenOn } from '@/shared/utils/platformBridge';
import { CastModal } from '../../components/CastModal';
import { CastOverlay } from '../../components/CastOverlay';
import { useCastMirror } from '../../components/useCastMirror';
import {
  useAnimeEpisodesForPlayer,
  usePlayerStream,
  useScTitleDetailForPlayer,
  useTwitchVodsForPlayer,
} from '../../hooks/usePlayerData';
import { usePlayerUiStore } from '../../stores/player.store';
import { buildPlayerUrl, parsePlayerTarget } from '../../utils/playerUrl';
import styles from './player-view.module.css';

interface ITrackOption {
  index: number;
  label: string;
}

const MINI_WIDTH = 344;
const MINI_HEIGHT = 194;

function getModuleHomePath(source: string): string {
  switch (source) {
    case 'youtube':
      return '/youtube';
    case 'twitch':
      return '/twitch';
    case 'sport':
      return '/sport';
    case 'anime':
      return '/anime';
    case 'movies_tv':
      return '/movies-tv';
    default:
      return '/';
  }
}

function clampMiniPosition(x: number, y: number): { x: number; y: number } {
  const maxX = Math.max(12, window.innerWidth - MINI_WIDTH - 12);
  const maxY = Math.max(68, window.innerHeight - MINI_HEIGHT - 12);
  return {
    x: Math.max(12, Math.min(maxX, Math.round(x))),
    y: Math.max(68, Math.min(maxY, Math.round(y))),
  };
}

function adjustLikeCountText(rawText: string, delta: number): string {
  const clean = String(rawText || '').trim();
  if (!delta) return clean;
  if (!clean || /^mi piace$|^like$/i.test(clean)) {
    return delta > 0 ? '1' : '';
  }
  // Numero intero con eventuali separatori delle migliaia (. , spazio)
  if (/^\d{1,3}(?:[.,\s ]\d{3})*$|^\d+$/.test(clean)) {
    const n = parseInt(clean.replace(/[.,\s ]/g, ''), 10);
    if (Number.isFinite(n)) {
      const next = Math.max(0, n + delta);
      return next > 0 ? next.toLocaleString('it-IT') : 'Mi piace';
    }
  }
  return clean;
}

export function PlayerPage() {
  const location = useLocation();
  const navigate = useNavigate();

  const isPlayerRoute = location.pathname === '/player';
  const currentPlayerUrl = isPlayerRoute ? `/player${location.search}` : '';
  const urlTarget = useMemo(
    () => (isPlayerRoute ? parsePlayerTarget(location.search) : null),
    [isPlayerRoute, location.search]
  );

  const playerExitBehavior = useAppShellStore((s) => s.playerExitBehavior);
  const rawSidebarExpanded = useAppShellStore((s) => s.sidebarExpanded);
  const sidebarExpanded = rawSidebarExpanded !== false;
  const toggleSidebar = useAppShellStore((s) => s.toggleSidebar);
  const theaterMode = !sidebarExpanded;

  const volume = usePlayerUiStore((s) => s.volume);
  const muted = usePlayerUiStore((s) => s.muted);
  const preferredTwitchQuality = usePlayerUiStore((s) => s.preferredTwitchQuality);
  const selectedSportStreamIndex = usePlayerUiStore((s) => s.selectedSportStreamIndex);
  const showTwitchVodsFallback = usePlayerUiStore((s) => s.showTwitchVodsFallback);
  const activeTarget = usePlayerUiStore((s) => s.activeTarget);
  const activePlayerUrl = usePlayerUiStore((s) => s.activePlayerUrl);
  const miniPlayerPos = usePlayerUiStore((s) => s.miniPlayerPos);
  const setVolume = usePlayerUiStore((s) => s.setVolume);
  const setMuted = usePlayerUiStore((s) => s.setMuted);
  const setPreferredTwitchQuality = usePlayerUiStore((s) => s.setPreferredTwitchQuality);
  const setSelectedSportStreamIndex = usePlayerUiStore((s) => s.setSelectedSportStreamIndex);
  const setShowTwitchVodsFallback = usePlayerUiStore((s) => s.setShowTwitchVodsFallback);
  const setActivePlayback = usePlayerUiStore((s) => s.setActivePlayback);
  const closePlayback = usePlayerUiStore((s) => s.closePlayback);
  const setMiniPlayerPos = usePlayerUiStore((s) => s.setMiniPlayerPos);

  const explicitCloseRef = useRef<boolean>(false);

  // Sincronizza l'URL di /player nello store persistente (ma MAI durante una chiusura esplicita dal tasto "Chiudi")
  useEffect(() => {
    if (explicitCloseRef.current) return;
    if (isPlayerRoute && urlTarget && currentPlayerUrl && activePlayerUrl !== currentPlayerUrl) {
      setActivePlayback(urlTarget, currentPlayerUrl);
    }
  }, [isPlayerRoute, urlTarget, currentPlayerUrl, activePlayerUrl, setActivePlayback]);

  // Mantiene referenza stabile di target quando si entra/esce dal mini-player per lo stesso contenuto
  const target = useMemo(() => {
    if (isPlayerRoute) {
      if (urlTarget && activeTarget && activePlayerUrl === currentPlayerUrl) {
        return activeTarget;
      }
      return urlTarget;
    }
    return activeTarget;
  }, [isPlayerRoute, urlTarget, activeTarget, activePlayerUrl, currentPlayerUrl]);

  const isMiniMode = !isPlayerRoute && Boolean(target);

  const playerFrameRef = useRef<HTMLDivElement | null>(null);
  const twixyDeckRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const ytIframeRef = useRef<HTMLIFrameElement | null>(null);
  const ytTimeRef = useRef<number>(0);
  const ytTimeAtRef = useRef<number>(0);
  const ytPausedRef = useRef<boolean>(false);
  const ytReadyRef = useRef<boolean>(false);
  const pendingYtSyncRef = useRef<{
    cmd: 'play' | 'pause' | 'seek' | 'sync';
    sec?: number;
    paused?: boolean;
    threshold?: number;
    forceSeek?: boolean;
  } | null>(null);
  const wpLeaderAnchorRef = useRef<{
    baseSec: number;
    receivedAtMs: number;
    paused: boolean;
  } | null>(null);
  const pendingPostSeekCatchupRef = useRef<boolean>(false);
  const leaderSeekPendingPlayRef = useRef<boolean>(false);
  const frameRef = useRef<HTMLDivElement | null>(null);
  const hlsRef = useRef<Hls | null>(null);
  const suppressSyncRef = useRef(false);
  const lastBroadcastTargetKeyRef = useRef('');
  const pausedAtRef = useRef<number>(0);
  const hudTimerRef = useRef<number | null>(null);
  const seekFeedbackTimerRef = useRef<number | null>(null);
  const seekAccumRef = useRef<number>(0);
  const hudHoveringControlsRef = useRef(false);
  const vodSectionRef = useRef<HTMLElement | null>(null);
  const resumePromptPendingRef = useRef(false);
  const resumeCheckedKeyRef = useRef('');
  const wasOnPlayerRouteRef = useRef<boolean>(isPlayerRoute);
  const dragStateRef = useRef<{
    active: boolean;
    offsetX: number;
    offsetY: number;
    moved: boolean;
  }>({ active: false, offsetX: 0, offsetY: 0, moved: false });

  const [resumePromptSec, setResumePromptSec] = useState<number | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isPip, setIsPip] = useState(false);
  const [showTwitchChat, setShowTwitchChat] = useState(true);
  const [twitchSidebarTab, setTwitchSidebarTab] = useState<'chat' | 'party'>('chat');
  const [wpNickDraft, setWpNickDraft] = useState('');
  const [wpInviteDraft, setWpInviteDraft] = useState('');
  const [wpInviteCopied, setWpInviteCopied] = useState(false);
  const [gamingMode, setGamingMode] = useState(false);
  const [liveUptimeSec, setLiveUptimeSec] = useState<number | null>(null);
  const [twixyTurboLevel, setTwixyTurboLevel] = useState<0 | 1 | 2>(1);
  const [twixySettingsLoaded, setTwixySettingsLoaded] = useState(false);
  const [mpvEmbeddedActive, setMpvEmbeddedActive] = useState(false);
  const [mpvNotice, setMpvNotice] = useState('');
  const mpvEmbeddedActiveRef = useRef(false);
  const mpvPlayingRef = useRef(true);
  const volumeRef = useRef(volume);
  const mutedRef = useRef(muted);
  const mpvVolTimerRef = useRef<number | null>(null);
  const mpvLastVolSentAtRef = useRef<number>(0);
  mpvEmbeddedActiveRef.current = mpvEmbeddedActive;
  volumeRef.current = volume;
  mutedRef.current = muted;
  const showTwixySettings = false;
  const [externalModalBlockingMpv, setExternalModalBlockingMpv] = useState(false);
  useEffect(() => {
    const onModalBlock = (ev: Event) => {
      const open = Boolean((ev as CustomEvent<{ open?: boolean }>).detail?.open);
      setExternalModalBlockingMpv(open);
    };
    window.addEventListener('scena:mpv-modal-block', onModalBlock);
    return () => window.removeEventListener('scena:mpv-modal-block', onModalBlock);
  }, []);
  const { data: globalSettingsResp } = useSettings();
  const twitchVideoFit = globalSettingsResp?.settings?.twitch_video_fit === 'fill' ? 'fill' : 'fit';
  const twitchPlaybackProfile =
    globalSettingsResp?.settings?.twitch_playback_profile === 'low_latency' ? 'low_latency' : 'stable_anti_ad';
  const overlayControlsMode = globalSettingsResp?.settings?.twitch_overlay_controls_mode !== false;
  const controlsHideDelayMs = globalSettingsResp?.settings?.twitch_controls_hide_delay_ms ?? 2500;
  const hideCursorOnIdle = globalSettingsResp?.settings?.twitch_hide_cursor_on_idle !== false;
  const [showYtAuthModal, setShowYtAuthModal] = useState(false);
  const [ytAuthModalReason, setYtAuthModalReason] = useState<string | undefined>(undefined);
  const [showCastModal, setShowCastModal] = useState(false);
  const [castSession, setCastSession] = useState<ICastSession | null>(null);
  const castSessionRef = useRef<ICastSession | null>(null);
  const lastCastMediaKeyRef = useRef<string>('');
  const lastCastSyncAtRef = useRef<number>(0);
  const castStartAtRef = useRef<number>(0);
  const castPositionRef = useRef<number>(0);
  const castMirrorRef = useRef<ReturnType<typeof useCastMirror> | null>(null);

  useEffect(() => {
    castSessionRef.current = castSession;
  }, [castSession]);
  const [showTwitchVodsDrawer, setShowTwitchVodsDrawer] = useState(false);
  const [liveLatencySec, setLiveLatencySec] = useState<number | null>(null);
  const [hudVisible, setHudVisible] = useState(true);
  const [seekFeedback, setSeekFeedback] = useState('');
  const [clipStudioOpen, setClipStudioOpen] = useState(false);
  const [clipDurationSec, setClipDurationSec] = useState(30);
  const [clipBufferSec, setClipBufferSec] = useState<number | null>(null);
  const [clipCreating, setClipCreating] = useState(false);
  const [clipResult, setClipResult] = useState<ITwitchClipResult | null>(null);
  const [clipError, setClipError] = useState('');
  const [clipCopied, setClipCopied] = useState(false);
  const [showWpChat, setShowWpChat] = useState(true);
  const [wpChatDraft, setWpChatDraft] = useState('');
  const [wpUnreadCount, setWpUnreadCount] = useState(0);
  const wpChatListRef = useRef<HTMLDivElement | null>(null);
  const wpPrevMsgCountRef = useRef<number>(0);
  const wpWasConnectedRef = useRef<boolean>(false);
  const [sportDetails, setSportDetails] = useState<ISportMatchDetails | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [playbackError, setPlaybackError] = useState<string | null>(null);
  const [hlsLevels, setHlsLevels] = useState<ITrackOption[]>([]);
  const [activeHlsLevel, setActiveHlsLevel] = useState(-1);
  const [audioTracks, setAudioTracks] = useState<ITrackOption[]>([]);
  const [activeAudioTrack, setActiveAudioTrack] = useState(-1);
  const [subtitleTracks, setSubtitleTracks] = useState<ITrackOption[]>([]);
  const [activeSubtitleTrack, setActiveSubtitleTrack] = useState(-1);
  const [youtubeOverrideUrl, setYoutubeOverrideUrl] = useState('');
  const [youtubeUseEmbedFallback, setYoutubeUseEmbedFallback] = useState(false);
  const [youtubeRuntimeFallbackReason, setYoutubeRuntimeFallbackReason] = useState('');
  const [diagOpen, setDiagOpen] = useState(false);
  const [diagHlsErrors, setDiagHlsErrors] = useState<string[]>([]);
  const [diagHttpStatuses, setDiagHttpStatuses] = useState<string[]>([]);
  const [twitchBackupUrl, setTwitchBackupUrl] = useState('');
  const [resolvingDomain, setResolvingDomain] = useState(false);

  // Stato interazione YouTube (Mi piace / Non mi piace / Commenti)
  const [localYtRating, setLocalYtRating] = useState<YouTubeRating | null>(null);
  const [localYtLikeText, setLocalYtLikeText] = useState<string | null>(null);
  const [ytRatingErr, setYtRatingErr] = useState('');
  const [commentDraft, setCommentDraft] = useState('');
  const [commentNotice, setCommentNotice] = useState('');
  const [localComments, setLocalComments] = useState<IYouTubeComment[]>([]);
  const [expandedReplies, setExpandedReplies] = useState<Record<string, boolean>>({});
  const [repliesByComment, setRepliesByComment] = useState<Record<string, IYouTubeComment[]>>({});
  const [repliesContinuationByComment, setRepliesContinuationByComment] = useState<Record<string, string>>({});
  const [repliesLoadingByComment, setRepliesLoadingByComment] = useState<Record<string, boolean>>({});
  const [repliesErrorByComment, setRepliesErrorByComment] = useState<Record<string, string>>({});
  const [replyOpenFor, setReplyOpenFor] = useState<string | null>(null);
  const [replyDraft, setReplyDraft] = useState('');
  const [replySubmitting, setReplySubmitting] = useState(false);
  const [replyInlineErr, setReplyInlineErr] = useState('');
  const [commentLikeState, setCommentLikeState] = useState<Record<string, { liked: boolean; countText: string }>>({});
  const [deletedCommentIds, setDeletedCommentIds] = useState<Record<string, boolean>>({});
  const [deletingCommentId, setDeletingCommentId] = useState<string | null>(null);
  const [ytDownloadOpen, setYtDownloadOpen] = useState(false);
  const [ytDownloadOpts, setYtDownloadOpts] = useState<IYouTubeDownloadOptionsResponse | null>(null);
  const [ytDownloadLoadingOpts, setYtDownloadLoadingOpts] = useState(false);
  const [ytDownloadErr, setYtDownloadErr] = useState('');
  const [ytDownloadFormat, setYtDownloadFormat] = useState<'mp4' | 'mp3'>('mp4');
  const [ytDownloadQuality, setYtDownloadQuality] = useState('1080p');
  const [ytDownloadProgress, setYtDownloadProgress] = useState<IYouTubeDownloadProgress | null>(null);
  const [autoNextEnabled, setAutoNextEnabled] = useState<boolean>(() => {
    try { const raw = window.localStorage.getItem('scena_player_autonext_v1'); return raw === null ? true : raw === '1'; } catch { return true; }
  });
  const [autoNextCountdown, setAutoNextCountdown] = useState<number | null>(null);
  const [introSkipEnabled, setIntroSkipEnabled] = useState<boolean>(() => {
    try { const raw = window.localStorage.getItem('scena_player_intro_skip_v1'); return raw === null ? true : raw === '1'; } catch { return true; }
  });
  const [sponsorSkipEnabled, setSponsorSkipEnabled] = useState<boolean>(() => {
    try { const raw = window.localStorage.getItem('scena_player_sponsor_skip_v1'); return raw === null ? true : raw === '1'; } catch { return true; }
  });
  const [skipSegments, setSkipSegments] = useState<ISkipSegment[]>([]);
  const [skipUndoToast, setSkipUndoToast] = useState<{ label: string; fromSec: number } | null>(null);
  const [manualIntroDismissed, setManualIntroDismissed] = useState(false);
  const skippedSegIdsRef = useRef<Set<string>>(new Set());
  const skipUndoTimerRef = useRef<number | null>(null);
  const [shareCopied, setShareCopied] = useState(false);
  const flushProgressNowRef = useRef<(useKeepalive?: boolean) => void>(() => {});
  const activeTargetKeyRef = useRef<string>('');
  const loadedStreamKeyRef = useRef<string>('');
  const hasRealPlaybackRef = useRef<boolean>(false);

  const { data: wpState } = useWatchPartyState();
  const isWpGuest = Boolean(wpState?.connected && !wpState.is_leader);
  const { createRoom, joinRoom, leaveRoom, sendMedia, sendControl, sendChat } = useWatchPartyActions();
  const sendMediaRef = useRef(sendMedia);
  const sendControlRef = useRef(sendControl);
  sendMediaRef.current = sendMedia;
  sendControlRef.current = sendControl;
  const { data: bookmarksData } = useBookmarks();
  const { upsert: upsertBookmark, remove: removeBookmark } = useBookmarkMutations();
  const queryClient = useQueryClient();

  const streamQuery = usePlayerStream(target, preferredTwitchQuality, selectedSportStreamIndex);
  const scDetailQuery = useScTitleDetailForPlayer(target);
  const animeEpisodesQuery = useAnimeEpisodesForPlayer(target);

  const ytVideoId = target?.source === 'youtube' ? target.mediaId : '';
  const ytEngagementQuery = useYouTubeVideoEngagement(ytVideoId, Boolean(ytVideoId) && !isMiniMode);
  const ytCommentsQuery = useYouTubeComments(ytVideoId, Boolean(ytVideoId) && !isMiniMode);
  const { rateVideo, postComment, replyToComment, likeComment, deleteComment } = useYouTubeMutations();

  const apiErr = streamQuery.error instanceof ScenaApiException ? streamQuery.error : null;
  const isTwitchOffline = target?.source === 'twitch' && apiErr?.code === 'CHANNEL_OFFLINE';
  const twitchVodsQuery = useTwitchVodsForPlayer(
    target?.source === 'twitch' ? target.mediaId : '',
    target?.source === 'twitch' && !isMiniMode && ((isTwitchOffline && showTwitchVodsFallback) || showTwitchVodsDrawer)
  );
  const twitchFavsQuery = useTwitchFavorites(target?.source === 'twitch' && !isMiniMode);
  const twitchFollowedQuery = useTwitchFollowed(target?.source === 'twitch' && !isMiniMode);
  const { toggleFavorite: toggleTwitchFavorite } = useTwitchMutations();

  useEffect(() => {
    setLocalYtRating(null);
    setLocalYtLikeText(null);
    setYtRatingErr('');
    setCommentDraft('');
    setCommentNotice('');
    setLocalComments([]);
    setExpandedReplies({});
    setRepliesByComment({});
    setRepliesContinuationByComment({});
    setRepliesLoadingByComment({});
    setRepliesErrorByComment({});
    setReplyOpenFor(null);
    setReplyDraft('');
    setCommentLikeState({});
    setDeletedCommentIds({});
    setDeletingCommentId(null);
    setYtDownloadOpen(false);
    setYtDownloadOpts(null);
    setYtDownloadErr('');
  }, [ytVideoId]);

  useEffect(() => {
    const off = window.scena?.youtube?.onDownloadProgress?.((prog) => setYtDownloadProgress(prog));
    return () => { off?.(); };
  }, []);

  const currentTargetIdentityKey = target
    ? `${target.source}:${target.mediaId}:${target.episodeId || ''}:${target.episodeNumber || ''}:${target.vodId || ''}`
    : '';

  useEffect(() => {
    activeTargetKeyRef.current = currentTargetIdentityKey;
    loadedStreamKeyRef.current = '';
    hasRealPlaybackRef.current = false;
    setCurrentTime(0);
    setDuration(0);
    setAutoNextCountdown(null);
    setSkipSegments([]);
    setSkipUndoToast(null);
    setManualIntroDismissed(false);
    skippedSegIdsRef.current = new Set();
    setYoutubeOverrideUrl('');
    setYoutubeUseEmbedFallback(false);
    setYoutubeRuntimeFallbackReason('');
    setDiagHlsErrors([]);
    setDiagHttpStatuses([]);
    setPlaybackError(null);
    setTwitchBackupUrl('');
    setShowTwitchVodsFallback(false);
    setClipStudioOpen(false);
    setClipResult(null);
    setClipError('');
    setClipBufferSec(null);
    setResumePromptSec(null);
    resumePromptPendingRef.current = false;
    resumeCheckedKeyRef.current = '';
    ytReadyRef.current = false;
    ytTimeRef.current = target?.startPosSec || 0;
    ytTimeAtRef.current = 0;
    ytPausedRef.current = Boolean(target?.startPaused);
    pendingYtSyncRef.current = null;
    wpLeaderAnchorRef.current = null;
    pendingPostSeekCatchupRef.current = false;
    leaderSeekPendingPlayRef.current = false;
  }, [currentTargetIdentityKey, target?.startPosSec, target?.startPaused, setShowTwitchVodsFallback]);

  // Calcola l'ID cronologia coerente con backend/watch_history.py
  const currentHistoryEntryId = useMemo(() => {
    if (!target) return '';
    if (target.source === 'twitch') {
      return target.vodId
        ? `twitch:vod:${target.vodId}`
        : `twitch:live:${target.mediaId.toLowerCase()}`;
    }
    if (target.source === 'anime') {
      const base = target.slug || target.mediaId.split(':')[0];
      return target.episodeNumber ? `anime:${base}:ep:${target.episodeNumber}` : `anime:${target.mediaId}`;
    }
    if (target.source === 'movies_tv') {
      const cleanId = target.mediaId.split(':')[0];
      const isTv =
        target.mediaType === 'tv' ||
        scDetailQuery.data?.title?.type === 'tv' ||
        Boolean(target.episodeId || target.episodeNumber);
      if (isTv) {
        const s = target.seasonNumber || scDetailQuery.data?.title?.current_season || 1;
        if (target.episodeNumber) return `movies_tv:tv:${cleanId}:s${s}:e${target.episodeNumber}`;
        if (target.episodeId) return `movies_tv:tv:${cleanId}:ep${target.episodeId}`;
      }
      return `movies_tv:movie:${cleanId}`;
    }
    return `${target.source}:${target.mediaId}`;
  }, [
    target,
    scDetailQuery.data?.title?.type,
    scDetailQuery.data?.title?.current_season,
  ]);

  // Prompt "Vuoi riprendere da X?" se esiste un minutaggio salvato
  useEffect(() => {
    if (!target || !currentHistoryEntryId || isMiniMode) {
      setResumePromptSec(null);
      resumePromptPendingRef.current = false;
      return;
    }
    if (target.source === 'movies_tv' && scDetailQuery.data?.title?.type === 'tv' && !target.episodeId) {
      return;
    }
    const isLive = Boolean(streamQuery.data?.isLive || (target.source === 'twitch' && !target.vodId) || target.source === 'sport');
    const isWpPeer = Boolean(wpState?.connected && !wpState.is_leader);
    if (isLive || isWpPeer || (target.startPosSec && target.startPosSec > 0)) {
      setResumePromptSec(null);
      resumePromptPendingRef.current = false;
      return;
    }

    const checkKey = `${currentHistoryEntryId}:${target.startPosSec || 0}`;
    if (resumeCheckedKeyRef.current === checkKey) return;
    resumeCheckedKeyRef.current = checkKey;

    let alive = true;
    scenaClient
      .getWatchHistory(target.source, 250)
      .then((res) => {
        if (!alive) return;
        const found = (res.items || []).find((it) => it.id === currentHistoryEntryId);
        if (!found) return;
        const savedSec = Number(found.progress_sec || 0);
        const durSec = Number(found.duration_sec || streamQuery.data?.durationSec || 0);
        if (durSec > 0 && durSec <= 65) return;
        const maxResumeSec = durSec > 0 ? Math.min(durSec - 30, durSec * 0.95) : Number.POSITIVE_INFINITY;
        if (savedSec > 30 && savedSec < maxResumeSec) {
          resumePromptPendingRef.current = true;
          setResumePromptSec(savedSec);
        }
      })
      .catch(() => { });

    return () => {
      alive = false;
    };
  }, [
    target,
    currentHistoryEntryId,
    isMiniMode,
    streamQuery.data?.isLive,
    scDetailQuery.data?.title?.type,
    wpState?.connected,
    wpState?.is_leader,
  ]);

  // Cronologia locale + sincronizzazione cronologia account YouTube
  useEffect(() => {
    if (!target) return;
    if (target.source === 'movies_tv' && scDetailQuery.data?.title?.type === 'tv' && !target.episodeId) {
      return;
    }

    const isLive = Boolean(streamQuery.data?.isLive || (target.source === 'twitch' && !target.vodId) || target.source === 'sport');

    const buildPayload = (progSec: number, durSec: number, forceProgress = false) => {
      const isTv =
        target.source === 'movies_tv' &&
        (target.mediaType === 'tv' ||
          scDetailQuery.data?.title?.type === 'tv' ||
          Boolean(target.episodeId || target.episodeNumber));
      const cleanId =
        target.source === 'movies_tv' ? target.mediaId.split(':')[0] : target.mediaId;
      const scSeason = target.seasonNumber || scDetailQuery.data?.title?.current_season || 1;
      const scEpObj =
        isTv && target.episodeId
          ? scDetailQuery.data?.title?.episodes?.find((e) => e.id === target.episodeId)
          : undefined;
      const computedTitle =
        target.source === 'movies_tv'
          ? scDetailQuery.data?.title?.name || target.title
          : streamQuery.data?.title || target.title;
      const computedSubtitle =
        target.source === 'anime'
          ? target.episodeNumber
            ? `Episodio ${target.episodeNumber}${target.lang ? ` · ${target.lang}` : ''}`
            : target.subtitle || 'Anime'
          : isTv
            ? `S${String(scSeason).padStart(2, '0')} E${String(target.episodeNumber || scEpObj?.number || 1).padStart(2, '0')}${scEpObj?.name ? ` · ${scEpObj.name}` : ''}`
            : target.source === 'movies_tv'
              ? 'Film'
              : target.source === 'twitch' && target.vodId
                ? target.subtitle || `${target.mediaId} · VOD Twitch`
                : streamQuery.data?.subtitle || target.subtitle || target.mediaId;

      return {
        source: target.source,
        kind:
          target.source === 'twitch'
            ? target.vodId
              ? 'vod'
              : 'live'
            : target.source === 'anime'
              ? 'episode'
              : isTv
                ? 'episode'
                : target.source === 'movies_tv'
                  ? 'movie'
                  : 'video',
        media_id: cleanId,
        title: computedTitle,
        subtitle: computedSubtitle,
        cover_url:
          target.coverUrl ||
          scDetailQuery.data?.title?.poster_url ||
          '',
        slug: target.slug || scDetailQuery.data?.title?.slug || '',
        media_type: target.source === 'movies_tv' ? (isTv ? 'tv' : 'movie') : target.mediaType || '',
        season_number: isTv ? scSeason : null,
        episode_id: isTv ? (target.episodeId ?? null) : null,
        episode_number:
          target.source === 'anime' || isTv ? (target.episodeNumber ?? scEpObj?.number ?? null) : null,
        lang: target.lang || '',
        vod_id: target.vodId || '',
        channel: target.source === 'twitch' ? target.mediaId : '',
        progress_sec: Math.max(0, Math.floor(progSec)),
        duration_sec: Math.max(0, Math.floor(durSec)),
        ...(forceProgress ? { force_progress: true } : {}),
        extra: {
          sportType: target.sportType,
          sportStreamIndex: target.sportStreamIndex,
        },
      };
    };

    const targetBmId =
      target.source === 'anime'
        ? `anime:${target.slug || target.mediaId.split(':')[0]}`
        : target.source === 'movies_tv'
          ? `movies_tv:${target.mediaId.split(':')[0]}`
          : target.source === 'twitch' && target.vodId
            ? `twitch:vod:${target.vodId}`
            : `${target.source}:${target.mediaId}`;

    const readPosition = (): { cur: number; dur: number } => {
      if (isLive) return { cur: 0, dur: 0 };
      if (loadedStreamKeyRef.current !== currentTargetIdentityKey || !hasRealPlaybackRef.current) {
        return { cur: 0, dur: Number(streamQuery.data?.durationSec || 0) };
      }
      if (target.source === 'youtube' && ytTimeRef.current > 0 && (!videoRef.current || !videoRef.current.currentTime)) {
        return { cur: ytTimeRef.current, dur: Number(streamQuery.data?.durationSec || 0) };
      }
      const videoEl = videoRef.current;
      const cur = videoEl && Number.isFinite(videoEl.currentTime) ? videoEl.currentTime : 0;
      const dur = videoEl && Number.isFinite(videoEl.duration) && videoEl.duration > 0 ? videoEl.duration : Number(streamQuery.data?.durationSec || 0);
      return { cur, dur };
    };

    const syncBookmarkProgress = (cur: number, dur: number, completed = false, useKeepalive = false) => {
      if (isLive || (!completed && cur < 3)) return;
      const isTv =
        target.source === 'movies_tv' &&
        (target.mediaType === 'tv' || scDetailQuery.data?.title?.type === 'tv' || Boolean(target.episodeId || target.episodeNumber));
      const scSeason = target.seasonNumber || scDetailQuery.data?.title?.current_season || 1;
      const scEpObj = isTv && target.episodeId ? scDetailQuery.data?.title?.episodes?.find((e) => e.id === target.episodeId) : undefined;
      scenaClient
        .updateBookmarkProgress(
          {
            id: targetBmId,
            progress_sec: Math.max(0, Math.floor(cur)),
            duration_sec: Math.max(0, Math.floor(dur)),
            season_number: isTv ? scSeason : target.source === 'anime' ? 1 : null,
            episode_number: target.source === 'anime' || isTv ? (target.episodeNumber ?? scEpObj?.number ?? null) : null,
            episode_id: isTv ? (target.episodeId ?? null) : null,
            completed,
            force: completed || cur >= 3,
          },
          useKeepalive
        )
        .then((res) => { if (res?.updated) queryClient.invalidateQueries({ queryKey: bookmarkKeys.all }); })
        .catch(() => { });
    };

    const pushProgress = (allowWhenPromptOpen = false) => {
      if (!allowWhenPromptOpen && resumePromptPendingRef.current) return;
      const { cur, dur } = readPosition();
      const sendCur = resumePromptPendingRef.current ? 0 : cur;
      if (!allowWhenPromptOpen && sendCur < 3) return;
      scenaClient.recordWatchHistory(buildPayload(sendCur, dur)).then((res) => { if (res.recorded) queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all }); }).catch(() => { });
      if (sendCur >= 3) syncBookmarkProgress(sendCur, dur, false, false);
      if (target.source === 'youtube' && sendCur > 5) scenaClient.reportYouTubePlayback(target.mediaId, Math.floor(sendCur)).catch(() => { });
    };

    pushProgress(true);
    if (target.source === 'youtube') scenaClient.reportYouTubePlayback(target.mediaId, 0).catch(() => { });

    const videoEl = videoRef.current;
    const onImmediateSave = (keepalive = false) => {
      if (isLive || resumePromptPendingRef.current) return;
      const { cur, dur } = readPosition();
      if (cur >= 3) {
        scenaClient.recordWatchHistory(buildPayload(cur, dur, true)).then((res) => { if (res.recorded) queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all }); }).catch(() => { });
        syncBookmarkProgress(cur, dur, false, keepalive);
        if (target.source === 'youtube') scenaClient.reportYouTubePlayback(target.mediaId, Math.floor(cur)).catch(() => { });
      }
    };
    flushProgressNowRef.current = onImmediateSave;

    const onPauseOrSeek = () => onImmediateSave(false);
    const onEndedSave = () => {
      if (isLive) return;
      const { cur, dur } = readPosition();
      const finalDur = dur > 0 ? dur : cur;
      if (finalDur > 0) {
        scenaClient.recordWatchHistory(buildPayload(finalDur, finalDur, true)).catch(() => { });
        syncBookmarkProgress(finalDur, finalDur, true, false);
      }
    };
    const onBeforeUnload = () => onImmediateSave(true);

    if (!isLive && videoEl) {
      videoEl.addEventListener('pause', onPauseOrSeek);
      videoEl.addEventListener('seeked', onPauseOrSeek);
      videoEl.addEventListener('ended', onEndedSave);
    }
    window.addEventListener('beforeunload', onBeforeUnload);
    window.addEventListener('pagehide', onBeforeUnload);
    const timer = isLive ? null : window.setInterval(() => pushProgress(false), 10_000);

    return () => {
      if (timer !== null) window.clearInterval(timer);
      if (videoEl) {
        videoEl.removeEventListener('pause', onPauseOrSeek);
        videoEl.removeEventListener('seeked', onPauseOrSeek);
        videoEl.removeEventListener('ended', onEndedSave);
      }
      window.removeEventListener('beforeunload', onBeforeUnload);
      window.removeEventListener('pagehide', onBeforeUnload);
      if (!isLive && !resumePromptPendingRef.current) {
        const { cur, dur } = readPosition();
        if (cur >= 3) {
          scenaClient.recordWatchHistory(buildPayload(cur, dur, true)).then(() => { queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all }); }).catch(() => { });
          syncBookmarkProgress(cur, dur, false, true);
        }
      }
    };
  }, [
    target?.source,
    target?.mediaId,
    target?.slug,
    target?.mediaType,
    target?.seasonNumber,
    target?.episodeId,
    target?.episodeNumber,
    target?.lang,
    target?.vodId,
    target?.title,
    target?.subtitle,
    target?.coverUrl,
    streamQuery.data?.title,
    streamQuery.data?.subtitle,
    streamQuery.data?.isLive,
    streamQuery.data?.durationSec,
    scDetailQuery.data?.title?.name,
    scDetailQuery.data?.title?.type,
    scDetailQuery.data?.title?.poster_url,
    queryClient,
  ]);

  // Controlla se esiste già una sessione Cast attiva
  useEffect(() => {
    scenaClient
      .getCastStatus()
      .then((res) => setCastSession(res.session || null))
      .catch(() => { });
  }, []);

  // (Reset per-target anticipato sopra gli effetti di cronologia/resume)

  // Se l'utente apre una Serie TV senza episodeId, seleziona l'episodio richiesto (es. da Bookmark Continua S2 E6) oppure il 1° della stagione
  useEffect(() => {
    if (
      isPlayerRoute &&
      target?.source === 'movies_tv' &&
      !target.episodeId &&
      scDetailQuery.data?.title?.type === 'tv' &&
      scDetailQuery.data.title.episodes.length > 0
    ) {
      const wantedEp =
        (target.episodeNumber
          ? scDetailQuery.data.title.episodes.find((ep) => ep.number === target.episodeNumber)
          : undefined) || scDetailQuery.data.title.episodes[0];
      const effSeason = target.seasonNumber || scDetailQuery.data.title.current_season || 1;
      navigate(
        buildPlayerUrl({
          ...target,
          mediaType: 'tv',
          seasonNumber: effSeason,
          episodeId: wantedEp.id,
          episodeNumber: wantedEp.number,
          subtitle: `S${String(effSeason).padStart(2, '0')} E${String(wantedEp.number).padStart(2, '0')} · ${wantedEp.name}`,
        }),
        { replace: true }
      );
    }
  }, [isPlayerRoute, target, scDetailQuery.data, navigate]);

  const effectiveUrl = twitchBackupUrl || youtubeOverrideUrl || streamQuery.data?.playbackUrl || '';
  const streamType = streamQuery.data?.streamType || 'hls';
  const audioUrl = streamQuery.data?.audioUrl || '';
  const useYouTubeIframe =
    target?.source === 'youtube' && (streamType === 'embed' || youtubeUseEmbedFallback);
  const rawYoutubeEmbed =
    streamQuery.data?.embedUrl ||
    (target?.source === 'youtube'
      ? `https://www.youtube-nocookie.com/embed/${encodeURIComponent(target.mediaId)}?autoplay=1&rel=0`
      : '');
  const youtubeEmbedSrc = useMemo(() => {
    if (target?.source === 'youtube' && target.mediaId) {
      const bridgeUrl = scenaClient.buildYouTubeEmbedBridgeUrl(
        target.mediaId,
        target.startPosSec || 0,
        Boolean(target.startPaused)
      );
      if (bridgeUrl) return bridgeUrl;
    }
    if (!rawYoutubeEmbed) return '';
    try {
      const u = new URL(rawYoutubeEmbed);
      u.searchParams.set('enablejsapi', '1');
      if (window.location.origin.startsWith('http')) {
        u.searchParams.set('origin', window.location.origin);
      } else {
        u.searchParams.delete('origin');
      }
      if (target?.startPosSec && target.startPosSec > 0) {
        u.searchParams.set('start', String(Math.floor(target.startPosSec)));
      }
      return u.toString();
    } catch {
      const sep = rawYoutubeEmbed.includes('?') ? '&' : '?';
      return `${rawYoutubeEmbed}${sep}enablejsapi=1`;
    }
  }, [rawYoutubeEmbed, target?.source, target?.mediaId, target?.startPosSec, target?.startPaused]);

  const activeModeLabel = useYouTubeIframe ? 'iframe' : streamType;
  const fallbackReasonLabel =
    youtubeRuntimeFallbackReason ||
    streamQuery.data?.fallbackReason ||
    (useYouTubeIframe ? 'Embed YouTube attivo' : 'Nessuno (flusso diretto)');

  const sanitizedDiagUrl = useMemo(() => {
    const raw = useYouTubeIframe ? youtubeEmbedSrc : effectiveUrl;
    if (!raw) return '—';
    try {
      const u = new URL(raw);
      u.searchParams.delete('token');
      const inner = u.searchParams.get('url');
      if (inner) {
        try {
          const iu = new URL(inner);
          iu.searchParams.delete('token');
          iu.searchParams.delete('sig');
          u.searchParams.set('url', iu.toString());
        } catch { }
      }
      return u.toString();
    } catch {
      return raw.replace(/([?&]token=)[^&]+/gi, '$1***');
    }
  }, [effectiveUrl, useYouTubeIframe, youtubeEmbedSrc]);

  const bumpHud = useCallback(
    (delayOverrideMs?: number) => {
      setHudVisible(true);
      if (hudTimerRef.current !== null) {
        window.clearTimeout(hudTimerRef.current);
        hudTimerRef.current = null;
      }
      const effectiveDelay =
        typeof delayOverrideMs === 'number' && delayOverrideMs > 0
          ? delayOverrideMs
          : isFullscreen
            ? 3000
            : controlsHideDelayMs;
      if (effectiveDelay > 0) {
        hudTimerRef.current = window.setTimeout(() => {
          if (!hudHoveringControlsRef.current) {
            setHudVisible(false);
          }
        }, effectiveDelay);
      }
    },
    [controlsHideDelayMs, isFullscreen]
  );

  useEffect(() => {
    const api = (window as unknown as {
      scena?: { onTwitchWebviewActivity?: (cb: () => void) => () => void };
    }).scena;
    if (!api?.onTwitchWebviewActivity) return;
    return api.onTwitchWebviewActivity(() => {
      if (!isMiniMode) bumpHud(3000);
    });
  }, [bumpHud, isMiniMode]);

  const sendYtBridgeCommand = useCallback(
    (payload: {
      cmd: 'play' | 'pause' | 'seek' | 'sync';
      sec?: number;
      paused?: boolean;
      threshold?: number;
      forceSeek?: boolean;
    }) => {
      const win = ytIframeRef.current?.contentWindow;
      if (!win || !ytReadyRef.current) {
        pendingYtSyncRef.current = payload;
        return;
      }
      try {
        win.postMessage({ scenaYt: true, ...payload }, '*');
        if (typeof payload.sec === 'number' && Number.isFinite(payload.sec) && payload.sec >= 0) {
          win.postMessage(JSON.stringify({ event: 'command', func: 'seekTo', args: [payload.sec, true] }), '*');
        }
        if (payload.cmd === 'pause' || payload.paused === true) {
          win.postMessage(JSON.stringify({ event: 'command', func: 'pauseVideo', args: [] }), '*');
        } else if (payload.cmd === 'play' || payload.paused === false) {
          win.postMessage(JSON.stringify({ event: 'command', func: 'playVideo', args: [] }), '*');
        }
      } catch { }
    },
    []
  );

  const handleTogglePip = useCallback(
    async (forceEnter = false) => {
      if (mpvEmbeddedActiveRef.current && target?.source === 'twitch' && !target?.vodId) {
        try {
          if (isPip && forceEnter) return;
          const nextPip = forceEnter ? true : !isPip;
          const frameRect = playerFrameRef.current?.getBoundingClientRect();
          const aspect = frameRect && frameRect.width > 10 && frameRect.height > 10
            ? Number((frameRect.width / frameRect.height).toFixed(4))
            : 16 / 9;
          const res = await scenaClient.setTwitchMpvPip({
            enabled: nextPip,
            width: 448,
            height: Math.round(448 / aspect),
            title: `${streamQuery.data?.twitchDisplayName || target.mediaId} — SCENA PiP`,
          });
          setIsPip(Boolean(res?.pip));
        } catch { }
        return;
      }

      const videoEl = videoRef.current;
      if (useYouTubeIframe && target?.source === 'youtube') {
        try {
          if (isPip && !forceEnter) {
            await window.scena?.youtube?.closePipWindow?.({ silent: false });
            setIsPip(false);
            return;
          }
          if (isPip && forceEnter) return;
          if (window.scena?.youtube?.openPipWindow) {
            const res = await window.scena.youtube.openPipWindow({
              embedUrl: youtubeEmbedSrc,
              title: streamQuery.data?.title || target.title,
              videoId: target.mediaId,
            });
            if (res?.ok) setIsPip(true);
          }
        } catch { }
        return;
      }

      if (!videoEl) return;
      try {
        if (document.pictureInPictureElement) {
          if (!forceEnter) await document.exitPictureInPicture();
        } else if (typeof videoEl.requestPictureInPicture === 'function') {
          await videoEl.requestPictureInPicture();
        }
      } catch { }
    },
    [isPip, streamQuery.data?.title, streamQuery.data?.twitchDisplayName, target, useYouTubeIframe, youtubeEmbedSrc]
  );

  // Tasto esplicito "Chiudi": salva istantaneamente il progresso, ferma tutto e chiude SENZA aprire PiP o mini-player
  const handleClosePlayback = useCallback(() => {
    explicitCloseRef.current = true;
    try {
      flushProgressNowRef.current(true);
    } catch { }
    try {
      videoRef.current?.pause();
      audioRef.current?.pause();
    } catch { }
    const returnPath = target ? getModuleHomePath(target.source) : '/';
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => { });
    }
    if (document.pictureInPictureElement) {
      document.exitPictureInPicture().catch(() => { });
    }
    window.scena?.youtube?.closePipWindow?.({ silent: true }).catch(() => { });
    scenaClient.stopTwitchMpv().catch(() => { });
    setIsPip(false);
    closePlayback();
    if (isPlayerRoute) {
      navigate(returnPath, { replace: true });
    }
  }, [closePlayback, isPlayerRoute, navigate, target]);

  // Comportamento all'uscita dalla pagina /player senza premere "Chiudi" (su TUTTI i moduli)
  useEffect(() => {
    const wasOnPlayer = wasOnPlayerRouteRef.current;
    wasOnPlayerRouteRef.current = isPlayerRoute;

    if (wasOnPlayer && !isPlayerRoute) {
      if (explicitCloseRef.current) {
        explicitCloseRef.current = false;
        return;
      }
      try {
        flushProgressNowRef.current(false);
      } catch { }
      if (!target) return;
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(() => { });
      }
      if (playerExitBehavior === 'stop') {
        closePlayback();
      } else if (playerExitBehavior === 'system_pip') {
        void handleTogglePip(true);
      }
      // Se 'mini_player' (default), il player resta attivo e si riduce nel mini-player in basso a destra
    } else if (!wasOnPlayer && isPlayerRoute) {
      explicitCloseRef.current = false;
      if (document.pictureInPictureElement) {
        document.exitPictureInPicture().catch(() => { });
      }
      if (isPip && useYouTubeIframe) {
        window.scena?.youtube?.closePipWindow?.({ silent: true }).catch(() => { });
        setIsPip(false);
      }
      if (isPip && mpvEmbeddedActiveRef.current) {
        scenaClient.setTwitchMpvPip({ enabled: false }).catch(() => { });
        setIsPip(false);
      }
    }
  }, [isPlayerRoute, target, playerExitBehavior, closePlayback, handleTogglePip, isPip, useYouTubeIframe]);

  // Riposiziona il mini-player dentro la finestra se viene ridimensionata
  useEffect(() => {
    if (!isMiniMode || !miniPlayerPos) return;
    const onResize = () => {
      const clamped = clampMiniPosition(miniPlayerPos.x, miniPlayerPos.y);
      if (clamped.x !== miniPlayerPos.x || clamped.y !== miniPlayerPos.y) {
        setMiniPlayerPos(clamped);
      }
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [isMiniMode, miniPlayerPos, setMiniPlayerPos]);

  const castMediaPayload = useMemo<ICastMediaPayload | null>(() => {
    if (!target) return null;
    if (!effectiveUrl && !youtubeEmbedSrc) return null;
    return {
      source: target.source,
      media_id: target.mediaId,
      title: streamQuery.data?.title || target.title,
      stream_type: useYouTubeIframe ? 'embed' : streamType,
      playback_url: effectiveUrl,
      audio_url: audioUrl || undefined,
      embed_url: youtubeEmbedSrc || undefined,
      is_live: Boolean(streamQuery.data?.isLive),
    };
  }, [
    target,
    effectiveUrl,
    youtubeEmbedSrc,
    streamQuery.data?.title,
    streamQuery.data?.isLive,
    useYouTubeIframe,
    streamType,
    audioUrl,
  ]);

  // Se una sessione Cast è attiva (es. ospite WatchParty in TV) e il leader cambia contenuto, aggiorna automaticamente la TV
  useEffect(() => {
    const sess = castSessionRef.current;
    if (!sess?.active) {
      lastCastMediaKeyRef.current = '';
      return;
    }
    if (!castMediaPayload) return;
    const mediaKey = `${castMediaPayload.source}|${castMediaPayload.playback_url || ''}|${castMediaPayload.embed_url || ''}|${castMediaPayload.title || ''}`;
    if (!mediaKey || lastCastMediaKeyRef.current === mediaKey) return;
    const prevKey = lastCastMediaKeyRef.current;
    lastCastMediaKeyRef.current = mediaKey;
    if (!prevKey) return;
    castStartAtRef.current = 0;
    castPositionRef.current = 0;

    const sessAny = sess as unknown as Record<string, unknown>;
    const devicePayload = {
      id: String(sessAny.device_id || sessAny.id || sess.device_name || 'cast-device'),
      name: String(sess.device_name || 'TV'),
      kind: String(sessAny.device_kind || sessAny.kind || 'chromecast'),
      ip: String(sessAny.device_ip || sessAny.ip || ''),
      port: Number(sessAny.device_port || sessAny.port || 8009),
      control_url: sess.control_url || '',
      rendering_control_url: sess.rendering_control_url || '',
      location: sess.location || '',
      udn: sess.udn || '',
    };
    const apiAny = scenaClient as unknown as {
      startCast?: (dev: Record<string, unknown>, media: ICastMediaPayload) => Promise<{ session?: ICastSession }>;
    };
    if (typeof apiAny.startCast === 'function') {
      apiAny
        .startCast(devicePayload, castMediaPayload)
        .then((res) => {
          if (res?.session) setCastSession(res.session);
        })
        .catch(() => { });
    }
  }, [castMediaPayload, castSession?.active]);

  // Montaggio media su HTML5 <video> + hls.js (+ <audio> per YouTube split adaptive)
  useEffect(() => {
    const videoEl = videoRef.current;
    const audioEl = audioRef.current;
    const isTwitchLiveMpvOnly = Boolean(isElectronDesktop() && target?.source === 'twitch' && !target?.vodId);
    if (!videoEl || !effectiveUrl || useYouTubeIframe || isTwitchLiveMpvOnly) return;

    setPlaybackError(null);
    setHlsLevels([]);
    setActiveHlsLevel(-1);
    setAudioTracks([]);
    setActiveAudioTrack(-1);
    setSubtitleTracks([]);
    setActiveSubtitleTrack(-1);

    if (hlsRef.current) {
      hlsRef.current.destroy();
      hlsRef.current = null;
    }

    const startSec = target?.startPosSec || 0;
    const startPaused = Boolean(target?.startPaused);

    const ensureUnmutedPlay = () => {
      if (streamType === 'split' && audioEl && audioUrl) {
        videoEl.muted = true;
        audioEl.muted = muted;
        audioEl.volume = volume > 0 ? volume : 0.9;
      } else {
        videoEl.muted = muted;
        videoEl.volume = volume > 0 ? volume : 0.9;
      }
      if (startPaused) {
        videoEl.pause();
        return;
      }
      videoEl.play().catch(() => {
        videoEl.muted = true;
        videoEl
          .play()
          .then(() => {
            if (!muted && streamType !== 'split') {
              videoEl.muted = false;
              videoEl.volume = volume > 0 ? volume : 0.9;
            }
          })
          .catch(() => { });
      });
    };

    let netRetryTimer: number | null = null;

    if (streamType === 'hls' && Hls.isSupported()) {
      const isLiveStream = Boolean(streamQuery.data?.isLive);
      const isTwitchLiveSource = isLiveStream && target?.source === 'twitch';
      const hls = new Hls(
        isTwitchLiveSource
          ? {
            enableWorker: true,
            lowLatencyMode: false,
            liveSyncDuration: twixyTurboLevel >= 2 ? 1.6 : twixyTurboLevel === 1 ? 2.4 : 5.5,
            liveMaxLatencyDuration: twixyTurboLevel >= 2 ? 3.8 : twixyTurboLevel === 1 ? 5.5 : 12.0,
            liveDurationInfinity: true,
            maxLiveSyncPlaybackRate: twixyTurboLevel >= 2 ? 1.15 : twixyTurboLevel === 1 ? 1.10 : 1.0,
            backBufferLength: twixyTurboLevel >= 2 ? 8 : 12,
            maxBufferLength: twixyTurboLevel >= 2 ? 6 : twixyTurboLevel === 1 ? 10 : 24,
            maxMaxBufferLength: twixyTurboLevel >= 2 ? 16 : 24,
            maxBufferHole: 0.5,
            highBufferWatchdogPeriod: 2,
            nudgeOffset: 0.15,
            nudgeMaxRetry: 10,
            fragLoadingMaxRetry: 6,
            levelLoadingMaxRetry: 6,
            capLevelToPlayerSize: false,
            abrEwmaDefaultEstimate: 25_000_000,
          }
          : isLiveStream
            ? {
              enableWorker: true,
              lowLatencyMode: false,
              backBufferLength: 30,
              maxBufferLength: 30,
              maxMaxBufferLength: 60,
              fragLoadingMaxRetry: 6,
              manifestLoadingMaxRetry: 6,
              levelLoadingMaxRetry: 6,
            }
            : {
              enableWorker: true,
              lowLatencyMode: false,
              maxBufferLength: 30,
              startPosition: startSec > 0 ? startSec : -1,
            }
      );
      hlsRef.current = hls;

      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        setHlsLevels(
          hls.levels.map((lvl, index) => ({
            index,
            label: lvl.height ? `${lvl.height}p` : `Livello ${index + 1}`,
          }))
        );
        if (target?.source === 'twitch' && hls.levels.length > 0) {
          const topIdx = hls.levels.length - 1;
          hls.currentLevel = topIdx;
          hls.loadLevel = topIdx;
          setActiveHlsLevel(topIdx);
        } else {
          setActiveHlsLevel(hls.currentLevel);
        }
        if (hls.audioTracks && hls.audioTracks.length > 0 && hls.audioTrack < 0) {
          hls.audioTrack = 0;
        }
        if (startSec > 0 && !streamQuery.data?.isLive) {
          videoEl.currentTime = startSec;
        }
        ensureUnmutedPlay();
      });

      hls.on(Hls.Events.AUDIO_TRACKS_UPDATED, () => {
        setAudioTracks(
          hls.audioTracks.map((tr, index) => ({
            index,
            label: tr.name || tr.lang || `Audio ${index + 1}`,
          }))
        );
        if (hls.audioTracks.length > 0 && hls.audioTrack < 0) {
          hls.audioTrack = 0;
        }
        setActiveAudioTrack(hls.audioTrack);
      });

      hls.on(Hls.Events.SUBTITLE_TRACKS_UPDATED, () => {
        setSubtitleTracks(
          hls.subtitleTracks.map((tr, index) => ({
            index,
            label: tr.name || tr.lang || `Sottotitoli ${index + 1}`,
          }))
        );
        setActiveSubtitleTrack(hls.subtitleTrack);
      });

      hls.on(Hls.Events.MANIFEST_LOADED, (_ev, data) => {
        const code = (data.networkDetails as { status?: number } | undefined)?.status;
        if (code) {
          setDiagHttpStatuses((prev) => [`MANIFEST HTTP ${code}`, ...prev].slice(0, 6));
        }
      });

      hls.on(Hls.Events.FRAG_LOADED, (_ev, data) => {
        const code = (data.networkDetails as { status?: number } | undefined)?.status;
        if (code) {
          setDiagHttpStatuses((prev) => {
            const label = `FRAG HTTP ${code}`;
            return prev[0] === label ? prev : [label, ...prev].slice(0, 6);
          });
        }
      });

      hls.on(Hls.Events.ERROR, (_ev, data) => {
        const httpCode = data.response?.code;
        if (httpCode) {
          setDiagHttpStatuses((prev) => [`ERR HTTP ${httpCode} (${data.details})`, ...prev].slice(0, 6));
        }
        setDiagHlsErrors((prev) =>
          [`[${data.fatal ? 'FATAL' : 'WARN'}] ${data.type}/${data.details}${httpCode ? ` HTTP ${httpCode}` : ''}`, ...prev].slice(0, 6)
        );
        if (data.fatal) {
          if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
            if (netRetryTimer) window.clearTimeout(netRetryTimer);
            netRetryTimer = window.setTimeout(() => {
              if (hlsRef.current === hls) hls.startLoad();
            }, 600);
          } else if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
            hls.recoverMediaError();
          } else if (
            target?.source === 'twitch' &&
            streamQuery.data?.backupPlaybackUrl &&
            !twitchBackupUrl
          ) {
            setTwitchBackupUrl(streamQuery.data.backupPlaybackUrl);
          } else if (target?.source === 'youtube') {
            setYoutubeRuntimeFallbackReason(`Errore HLS fatale: ${data.details}`);
            setYoutubeUseEmbedFallback(true);
          } else {
            setPlaybackError(`Errore riproduzione HLS (${data.details}).`);
          }
        }
      });

      hls.loadSource(effectiveUrl);
      hls.attachMedia(videoEl);
    } else {
      videoEl.src = effectiveUrl;
      videoEl.load();
      if (streamType === 'split' && audioEl && audioUrl) {
        audioEl.src = audioUrl;
        audioEl.load();
      }
      const onLoaded = () => {
        if (startSec > 0 && !streamQuery.data?.isLive) {
          videoEl.currentTime = startSec;
          if (streamType === 'split' && audioEl && audioUrl) {
            audioEl.currentTime = startSec;
          }
        }
        ensureUnmutedPlay();
      };
      videoEl.addEventListener('loadedmetadata', onLoaded, { once: true });
    }

    return () => {
      if (netRetryTimer) window.clearTimeout(netRetryTimer);
      if (hlsRef.current) {
        hlsRef.current.destroy();
        hlsRef.current = null;
      }
      videoEl.pause();
      videoEl.removeAttribute('src');
      videoEl.load();
      if (audioEl) {
        audioEl.pause();
        audioEl.removeAttribute('src');
        audioEl.load();
      }
    };
  }, [
    effectiveUrl,
    streamType,
    audioUrl,
    streamQuery.data?.isLive,
    streamQuery.data?.backupPlaybackUrl,
    target?.startPosSec,
    target?.source,
    target?.mediaId,
    target?.vodId,
    selectedSportStreamIndex,
    twitchBackupUrl,
    twixyTurboLevel,
    isMiniMode,
    useYouTubeIframe,
  ]);

  // Volume & Mute sync
  useEffect(() => {
    const videoEl = videoRef.current;
    const audioEl = audioRef.current;
    if (streamType === 'split' && audioEl && audioUrl) {
      if (videoEl) videoEl.muted = true;
      audioEl.volume = volume;
      audioEl.muted = muted;
    } else if (videoEl) {
      videoEl.volume = volume;
      videoEl.muted = muted;
    }
    if (useYouTubeIframe && ytIframeRef.current?.contentWindow) {
      try {
        ytIframeRef.current.contentWindow.postMessage(
          JSON.stringify({ event: 'command', func: 'setVolume', args: [Math.round(volume * 100)] }),
          '*'
        );
        ytIframeRef.current.contentWindow.postMessage(
          JSON.stringify({ event: 'command', func: muted ? 'mute' : 'unMute', args: [] }),
          '*'
        );
      } catch { }
    }
  }, [volume, muted, streamType, audioUrl, useYouTubeIframe]);

  // Volume & Mute MPV sincronizzati direttamente (indipendenti da <video>, con throttle 35ms per drag fluido)
  useEffect(() => {
    if (!mpvEmbeddedActive) return;
    scenaClient.sendTwitchMpvCommand('mute', muted).catch(() => { });
  }, [mpvEmbeddedActive, muted]);

  useEffect(() => {
    if (!mpvEmbeddedActive) return;
    scenaClient.sendTwitchMpvCommand('video_fit', twitchVideoFit).catch(() => { });
  }, [mpvEmbeddedActive, twitchVideoFit]);

  useEffect(() => {
    if (!mpvEmbeddedActive) return;
    const pct = Math.max(0, Math.min(100, Math.round(volume * 100)));
    const now = performance.now();
    const sendNow = () => {
      mpvLastVolSentAtRef.current = performance.now();
      scenaClient.sendTwitchMpvCommand('volume', pct).catch(() => { });
    };
    if (mpvVolTimerRef.current !== null) {
      window.clearTimeout(mpvVolTimerRef.current);
      mpvVolTimerRef.current = null;
    }
    if (now - mpvLastVolSentAtRef.current >= 35) {
      sendNow();
    } else {
      mpvVolTimerRef.current = window.setTimeout(() => {
        mpvVolTimerRef.current = null;
        sendNow();
      }, 35);
    }
    return () => {
      if (mpvVolTimerRef.current !== null) {
        window.clearTimeout(mpvVolTimerRef.current);
        mpvVolTimerRef.current = null;
      }
    };
  }, [mpvEmbeddedActive, volume]);

  // Eventi video + sincronizzazione audio split + controllo WatchParty Leader
  useEffect(() => {
    const videoEl = videoRef.current;
    const audioEl = audioRef.current;
    if (!videoEl || useYouTubeIframe) return;

    const isLeaderConnected = Boolean(wpState?.connected && wpState.is_leader);
    const isPeerConnected = Boolean(wpState?.connected && !wpState.is_leader);

    const isTimeBuffered = (sec: number): boolean => {
      try {
        const b = videoEl.buffered;
        for (let i = 0; i < b.length; i += 1) {
          if (sec >= b.start(i) - 0.15 && sec <= b.end(i) + 0.15) return true;
        }
      } catch { }
      return false;
    };

    const getExpectedLeaderSec = (): number | null => {
      const anchor = wpLeaderAnchorRef.current;
      if (!anchor) return null;
      return anchor.paused
        ? anchor.baseSec
        : Math.max(0, anchor.baseSec + (Date.now() - anchor.receivedAtMs) / 1000);
    };

    const onPlay = () => {
      if (!castSessionRef.current?.active) setIsPlaying(true);
      if (streamType === 'split' && audioEl && audioUrl) {
        if (Math.abs(audioEl.currentTime - videoEl.currentTime) > 0.25) {
          audioEl.currentTime = videoEl.currentTime;
        }
        audioEl.play().catch(() => { });
      }
      if (isLeaderConnected && !suppressSyncRef.current && !castSessionRef.current?.active) {
        sendControlRef.current.mutate({
          action: 'play',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: false,
        });
      }
    };

    const onPlaying = () => {
      if (isLeaderConnected && leaderSeekPendingPlayRef.current && !suppressSyncRef.current) {
        leaderSeekPendingPlayRef.current = false;
        sendControlRef.current.mutate({
          action: 'sync',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: videoEl.paused,
        });
      }
      if (isPeerConnected && pendingPostSeekCatchupRef.current && !streamQuery.data?.isLive) {
        pendingPostSeekCatchupRef.current = false;
        const expected = getExpectedLeaderSec();
        const anchor = wpLeaderAnchorRef.current;
        if (expected !== null && anchor && !anchor.paused) {
          const drift = expected - (videoEl.currentTime || 0);
          if (Math.abs(drift) > 0.35 && Math.abs(drift) < 12 && (isTimeBuffered(expected) || drift > 0.5)) {
            suppressSyncRef.current = true;
            videoEl.currentTime = expected;
            if (audioEl && streamType === 'split') {
              audioEl.currentTime = expected;
            }
            window.setTimeout(() => {
              suppressSyncRef.current = false;
            }, 350);
          }
        }
      }
    };

    const onPause = () => {
      if (!castSessionRef.current?.active) setIsPlaying(false);
      if (videoEl.playbackRate !== 1) videoEl.playbackRate = 1;
      if (streamType === 'split' && audioEl) {
        audioEl.pause();
      }
      if (isLeaderConnected && !suppressSyncRef.current && !castSessionRef.current?.active) {
        sendControlRef.current.mutate({
          action: 'pause',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: true,
        });
      }
    };

    const onTimeUpdate = () => {
      const ct = videoEl.currentTime || 0;
      if (ct > 0.5) {
        loadedStreamKeyRef.current = activeTargetKeyRef.current;
        hasRealPlaybackRef.current = true;
      }
      if (castSessionRef.current?.active) return;
      setCurrentTime(ct);
      if (Number.isFinite(videoEl.duration)) {
        setDuration(videoEl.duration);
      }
      if (streamType === 'split' && audioEl && audioUrl && !videoEl.paused) {
        if (Math.abs(audioEl.currentTime - videoEl.currentTime) > 0.35) {
          audioEl.currentTime = videoEl.currentTime;
        }
      }
      if (isPeerConnected && !streamQuery.data?.isLive && videoEl.playbackRate !== 1) {
        const expected = getExpectedLeaderSec();
        if (expected === null || Math.abs(expected - (videoEl.currentTime || 0)) <= 0.16) {
          videoEl.playbackRate = 1;
        }
      }
    };

    const onSeeked = () => {
      if (streamType === 'split' && audioEl && audioUrl) {
        audioEl.currentTime = videoEl.currentTime;
      }
      if (isLeaderConnected && !suppressSyncRef.current && !castSessionRef.current?.active) {
        leaderSeekPendingPlayRef.current = !videoEl.paused;
        sendControlRef.current.mutate({
          action: 'seek',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: videoEl.paused,
        });
      }
    };

    const onEnterPip = () => setIsPip(true);
    const onLeavePip = () => {
      setIsPip(false);
      if (!isPlayerRoute && playerExitBehavior === 'system_pip') {
        closePlayback();
      }
    };

    const onError = () => {
      if (target?.source === 'youtube') {
        setYoutubeRuntimeFallbackReason('Errore elemento <video> HTML5 (codec/proxy)');
        setYoutubeUseEmbedFallback(true);
        return;
      }
      setDiagHlsErrors((prev) => ['[FATAL] HTML5 <video> error', ...prev].slice(0, 6));
      setPlaybackError('Impossibile decodificare o riprodurre il flusso video selezionato.');
    };

    videoEl.addEventListener('play', onPlay);
    videoEl.addEventListener('playing', onPlaying);
    videoEl.addEventListener('pause', onPause);
    videoEl.addEventListener('timeupdate', onTimeUpdate);
    videoEl.addEventListener('seeked', onSeeked);
    videoEl.addEventListener('enterpictureinpicture', onEnterPip);
    videoEl.addEventListener('leavepictureinpicture', onLeavePip);
    videoEl.addEventListener('error', onError);

    return () => {
      if (videoEl.playbackRate !== 1) videoEl.playbackRate = 1;
      videoEl.removeEventListener('play', onPlay);
      videoEl.removeEventListener('playing', onPlaying);
      videoEl.removeEventListener('pause', onPause);
      videoEl.removeEventListener('timeupdate', onTimeUpdate);
      videoEl.removeEventListener('seeked', onSeeked);
      videoEl.removeEventListener('enterpictureinpicture', onEnterPip);
      videoEl.removeEventListener('leavepictureinpicture', onLeavePip);
      videoEl.removeEventListener('error', onError);
    };
  }, [
    streamType,
    audioUrl,
    wpState?.connected,
    wpState?.is_leader,
    streamQuery.data?.isLive,
    target?.source,
    useYouTubeIframe,
    isPlayerRoute,
    playerExitBehavior,
    closePlayback,
  ]);

  // Applica sportStreamIndex da URL
  useEffect(() => {
    if (target?.source === 'sport') {
      setSelectedSportStreamIndex(typeof target.sportStreamIndex === 'number' ? target.sportStreamIndex : 0);
    }
  }, [target?.source, target?.mediaId, target?.sportStreamIndex, setSelectedSportStreamIndex]);

  // Leader: invia automaticamente evento WatchParty `media`
  useEffect(() => {
    if (!target || !wpState?.connected || !wpState.is_leader) return;
    const sportIdx = target.source === 'sport' ? selectedSportStreamIndex : undefined;
    const key = `${wpState.room_code}:${target.source}:${target.mediaId}:${target.episodeId || ''}:${target.episodeNumber || ''}:${target.vodId || ''}:${sportIdx ?? ''}`;
    if (lastBroadcastTargetKeyRef.current === key) return;
    lastBroadcastTargetKeyRef.current = key;

    const videoEl = videoRef.current;
    const curPosSec = useYouTubeIframe
      ? ytTimeRef.current || target.startPosSec || 0
      : (videoEl && videoEl.currentTime > 0 ? videoEl.currentTime : target.startPosSec) || 0;
    const isTwitchLiveTarget = target.source === 'twitch' && !target.vodId;
    const curPaused = isTwitchLiveTarget
      ? !mpvPlayingRef.current
      : useYouTubeIframe
        ? ytPausedRef.current
        : Boolean(videoEl ? videoEl.paused : false);
    sendMediaRef.current.mutate({
      source: target.source,
      media_id: target.mediaId,
      title: streamQuery.data?.title || target.title,
      pos_ms: Math.round(curPosSec * 1000),
      paused: curPaused,
      extra: {
        slug: target.slug,
        seasonNumber: target.seasonNumber,
        episodeId: target.episodeId,
        episodeNumber: target.episodeNumber,
        lang: target.lang,
        sportType: target.sportType,
        sportStreamIndex: sportIdx,
        vodId: target.vodId,
        coverUrl: target.coverUrl,
      },
    });
  }, [target, selectedSportStreamIndex, wpState?.connected, wpState?.is_leader, wpState?.room_code, streamQuery.data?.title, useYouTubeIframe]);

  // YouTube Embed Bridge + IFrame Player API
  useEffect(() => {
    if (!useYouTubeIframe) return;
    const isLeaderConnected = Boolean(wpState?.connected && wpState.is_leader);

    const handleYtStateUpdate = (curTime: number | undefined, dur: number | undefined, playerState: number | undefined) => {
      const prevTime = ytTimeRef.current;
      const prevAt = ytTimeAtRef.current;
      const prevPaused = ytPausedRef.current;

      if (typeof dur === 'number' && Number.isFinite(dur) && dur > 0) {
        setDuration(dur);
      }

      if (typeof curTime === 'number' && Number.isFinite(curTime)) {
        const now = Date.now();
        const elapsed = prevAt > 0 && !prevPaused ? (now - prevAt) / 1000 : 0;
        const expected = prevTime + elapsed;
        const jumped = prevAt > 0 && Math.abs(curTime - expected) > 1.6;
        if (curTime > 0.5) {
          loadedStreamKeyRef.current = activeTargetKeyRef.current;
          hasRealPlaybackRef.current = true;
        }
        ytTimeRef.current = curTime;
        ytTimeAtRef.current = now;
        if (!castSessionRef.current?.active) setCurrentTime(curTime);
        if (jumped && isLeaderConnected && !suppressSyncRef.current) {
          sendControlRef.current.mutate({
            action: 'seek',
            pos_ms: Math.round(curTime * 1000),
            paused: ytPausedRef.current,
          });
        }
      }

      if (typeof playerState === 'number') {
        if (playerState === 1) {
          ytPausedRef.current = false;
          setIsPlaying(true);
          if (isLeaderConnected && !suppressSyncRef.current && prevPaused) {
            sendControlRef.current.mutate({
              action: 'play',
              pos_ms: Math.round(ytTimeRef.current * 1000),
              paused: false,
            });
          }
        } else if (playerState === 2) {
          ytPausedRef.current = true;
          setIsPlaying(false);
          if (isLeaderConnected && !suppressSyncRef.current && !prevPaused) {
            sendControlRef.current.mutate({
              action: 'pause',
              pos_ms: Math.round(ytTimeRef.current * 1000),
              paused: true,
            });
          }
        }
      }
    };

    const onMessage = (ev: MessageEvent) => {
      let data: unknown = ev.data;
      if (typeof data === 'string') {
        try {
          data = JSON.parse(data);
        } catch {
          return;
        }
      }
      if (!data || typeof data !== 'object') return;
      const obj = data as Record<string, unknown>;

      if (obj.scenaYt === true) {
        if (obj.type === 'activity') {
          bumpHud();
          return;
        }
        if (obj.type === 'ready') {
          ytReadyRef.current = true;
          if (pendingYtSyncRef.current) {
            const pending = pendingYtSyncRef.current;
            pendingYtSyncRef.current = null;
            sendYtBridgeCommand(pending);
          }
          return;
        }
        if (obj.type === 'state') {
          ytReadyRef.current = true;
          handleYtStateUpdate(
            typeof obj.currentTime === 'number' ? obj.currentTime : undefined,
            typeof obj.duration === 'number' ? obj.duration : undefined,
            typeof obj.playerState === 'number' ? obj.playerState : undefined
          );
          return;
        }
      }

      if (typeof ev.origin === 'string' && !ev.origin.includes('youtube')) return;
      const info = obj.info as Record<string, unknown> | undefined;
      if (!info || typeof info !== 'object') return;
      ytReadyRef.current = true;
      handleYtStateUpdate(
        typeof info.currentTime === 'number' ? info.currentTime : undefined,
        typeof info.duration === 'number' ? info.duration : undefined,
        typeof info.playerState === 'number' ? info.playerState : undefined
      );
    };

    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [useYouTubeIframe, wpState?.connected, wpState?.is_leader, sendYtBridgeCommand, bumpHud]);

  // Leader: heartbeat periodico WatchParty ogni 3s
  useEffect(() => {
    if (!wpState?.connected || !wpState.is_leader || streamQuery.data?.isLive) return;
    const timer = window.setInterval(() => {
      if (suppressSyncRef.current) return;
      if (useYouTubeIframe) {
        if (ytPausedRef.current) return;
        sendControlRef.current.mutate({
          action: 'sync',
          pos_ms: Math.round(ytTimeRef.current * 1000),
          paused: false,
        });
        return;
      }
      const videoEl = videoRef.current;
      if (!videoEl || videoEl.paused) return;
      sendControlRef.current.mutate({
        action: 'sync',
        pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
        paused: false,
      });
    }, 3_000);
    return () => window.clearInterval(timer);
  }, [wpState?.connected, wpState?.is_leader, useYouTubeIframe, streamQuery.data?.isLive]);

  // Leader: invia posizione esatta su join / req_sync
  useEffect(() => {
    if (!wpState?.connected || !wpState.is_leader) return;
    return subscribeWatchPartyRemoteEvent((msg) => {
      const ev = msg.event?.event;
      if (ev !== 'join' && ev !== 'req_sync') return;
      if (mpvEmbeddedActiveRef.current) {
        sendControlRef.current.mutate({
          action: 'sync',
          pos_ms: 0,
          paused: !mpvPlayingRef.current,
        });
        return;
      }
      if (useYouTubeIframe) {
        sendControlRef.current.mutate({
          action: 'sync',
          pos_ms: Math.round(ytTimeRef.current * 1000),
          paused: ytPausedRef.current,
        });
        return;
      }
      const videoEl = videoRef.current;
      if (!videoEl) return;
      sendControlRef.current.mutate({
        action: 'sync',
        pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
        paused: videoEl.paused,
      });
    });
  }, [wpState?.connected, wpState?.is_leader, useYouTubeIframe]);

  // Peer: ricevi comandi playback WatchParty
  useEffect(() => {
    return subscribeWatchPartyRemoteEvent((msg) => {
      if (msg.state?.is_leader) return;
      const ev = msg.event?.event;
      const pkt = msg.event?.packet || {};

      if (ev === 'play' || ev === 'pause' || ev === 'seek' || ev === 'sync' || ev === 'media') {
        let targetSec = Math.max(0, Number(pkt.pos_ms || 0) / 1000);
        const shouldPause = Boolean(pkt.paused);
        const isLiveNow = Boolean(streamQuery.data?.isLive);
        if (!shouldPause && pkt.ts && !isLiveNow) {
          const offset = Number(msg.state?.clock_offset_sec || 0);
          const transit = Date.now() / 1000 + offset - Number(pkt.ts);
          if (transit > 0 && transit < 4) {
            targetSec += transit;
          }
        }

        wpLeaderAnchorRef.current = {
          baseSec: targetSec,
          receivedAtMs: Date.now(),
          paused: shouldPause,
        };

        const isExplicitSeek = ev === 'seek' || ev === 'pause' || ev === 'media';
        suppressSyncRef.current = true;

        // Sincronizza play / pause / seek verso la TV in Cast se l'ospite sta trasmettendo
        if (castSessionRef.current?.active) {
          const nowMs = Date.now();
          const castAction = shouldPause ? 'pause' : ev === 'seek' || ev === 'media' ? 'seek' : 'play';
          if (isExplicitSeek || ev === 'play' || nowMs - lastCastSyncAtRef.current > 2500) {
            lastCastSyncAtRef.current = nowMs;
            scenaClient
              .castControl(castAction, { position_sec: !isLiveNow ? targetSec : undefined })
              .catch(() => { });
          }
        }

        if (mpvEmbeddedActiveRef.current || (isElectronDesktop() && target?.source === 'twitch' && !target?.vodId)) {
          const wasPaused = !mpvPlayingRef.current;
          mpvPlayingRef.current = !shouldPause;
          setIsPlaying(!shouldPause);
          if (shouldPause) {
            scenaClient.sendTwitchMpvCommand('pause', true).catch(() => { });
          } else if (wasPaused && (ev === 'play' || ev === 'sync')) {
            scenaClient.sendTwitchMpvCommand('pause', false).catch(() => { });
            scenaClient.sendTwitchMpvCommand('reload').catch(() => { });
          } else {
            scenaClient.sendTwitchMpvCommand('pause', false).catch(() => { });
          }
          window.setTimeout(() => {
            suppressSyncRef.current = false;
          }, 400);
          return;
        }

        if (useYouTubeIframe) {
          const driftThreshold = isExplicitSeek ? 0.45 : 0.9;
          sendYtBridgeCommand({
            cmd: shouldPause ? 'pause' : ev === 'seek' ? 'seek' : ev === 'play' ? 'play' : 'sync',
            sec: !isLiveNow ? targetSec : undefined,
            paused: shouldPause,
            threshold: driftThreshold,
            forceSeek: isExplicitSeek && !isLiveNow && Math.abs(ytTimeRef.current - targetSec) > driftThreshold,
          });
          if (!isLiveNow && Math.abs(ytTimeRef.current - targetSec) > driftThreshold) {
            ytTimeRef.current = targetSec;
            ytTimeAtRef.current = Date.now();
          }
          ytPausedRef.current = shouldPause;
          window.setTimeout(() => {
            suppressSyncRef.current = false;
          }, 550);
          return;
        }

        const videoEl = videoRef.current;
        if (!videoEl) {
          suppressSyncRef.current = false;
          return;
        }

        if (isLiveNow) {
          if (!shouldPause && (ev === 'sync' || ev === 'play')) {
            const hls = hlsRef.current;
            if (hls && typeof hls.liveSyncPosition === 'number' && Number.isFinite(hls.liveSyncPosition)) {
              const behind = hls.liveSyncPosition - (videoEl.currentTime || 0);
              if (behind > 2.5) {
                videoEl.currentTime = hls.liveSyncPosition;
              }
            }
          }
          if (shouldPause && !videoEl.paused) {
            videoEl.pause();
          } else if (!shouldPause && videoEl.paused) {
            videoEl.play().catch(() => { });
          }
          window.setTimeout(() => {
            suppressSyncRef.current = false;
          }, 400);
          return;
        }

        const curSec = videoEl.currentTime || 0;
        const drift = targetSec - curSec;
        const absDrift = Math.abs(drift);
        const isBuffered = (() => {
          try {
            const b = videoEl.buffered;
            for (let i = 0; i < b.length; i += 1) {
              if (targetSec >= b.start(i) - 0.15 && targetSec <= b.end(i) + 0.15) return true;
            }
          } catch { }
          return false;
        })();

        if (isExplicitSeek) {
          videoEl.playbackRate = 1;
          if (absDrift > 0.35) {
            videoEl.currentTime = targetSec;
            if (audioRef.current && streamType === 'split') {
              audioRef.current.currentTime = targetSec;
            }
            pendingPostSeekCatchupRef.current = !shouldPause && !isBuffered;
          }
        } else {
          if (absDrift <= 0.35) {
            if (videoEl.playbackRate !== 1) videoEl.playbackRate = 1;
          } else if (absDrift > 1.6 || (absDrift > 0.8 && isBuffered)) {
            videoEl.playbackRate = 1;
            videoEl.currentTime = targetSec;
            if (audioRef.current && streamType === 'split') {
              audioRef.current.currentTime = targetSec;
            }
            pendingPostSeekCatchupRef.current = !shouldPause && !isBuffered;
          } else if (!shouldPause) {
            videoEl.playbackRate = drift > 0 ? 1.08 : 0.92;
          }
        }

        if (shouldPause && !videoEl.paused) {
          videoEl.playbackRate = 1;
          videoEl.pause();
        } else if (!shouldPause && videoEl.paused) {
          videoEl.play().catch(() => { });
        }
        window.setTimeout(() => {
          suppressSyncRef.current = false;
        }, 400);
      }
    });
  }, [streamQuery.data?.isLive, streamType, useYouTubeIframe, sendYtBridgeCommand]);

  // Sport VAZN extra
  useEffect(() => {
    if (target?.source !== 'sport' || isMiniMode) {
      setSportDetails(null);
      return;
    }
    let alive = true;
    const mid = Number(target.mediaId);
    const st = target.sportType || 1;
    if (!Number.isFinite(mid) || mid <= 0) return;
    const load = () => {
      scenaClient
        .getSportMatchDetails(mid, st)
        .then((res) => {
          if (alive) setSportDetails(res);
        })
        .catch(() => { });
    };
    load();
    const t = window.setInterval(load, 25_000);
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, [target?.source, target?.mediaId, target?.sportType, isMiniMode]);

  // Live latency readout
  useEffect(() => {
    if (!streamQuery.data?.isLive) {
      setLiveLatencySec(null);
      return;
    }
    const timer = window.setInterval(() => {
      const hls = hlsRef.current;
      if (hls && typeof hls.latency === 'number' && Number.isFinite(hls.latency) && hls.latency >= 0) {
        setLiveLatencySec(Math.round(hls.latency * 10) / 10);
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [streamQuery.data?.isLive]);

  useEffect(() => {
    bumpHud();
  }, [target?.source, target?.mediaId, target?.episodeId, target?.vodId, isPlaying, bumpHud]);

  useEffect(() => {
    return () => {
      if (hudTimerRef.current !== null) window.clearTimeout(hudTimerRef.current);
      if (seekFeedbackTimerRef.current !== null) window.clearTimeout(seekFeedbackTimerRef.current);
    };
  }, []);

  const snapToLiveEdge = useCallback((forceReload = false) => {
    if (mpvEmbeddedActive) {
      mpvPlayingRef.current = true;
      scenaClient.sendTwitchMpvCommand('pause', false).catch(() => { });
      scenaClient.sendTwitchMpvCommand('reload').catch(() => { });
      setIsPlaying(true);
      if (wpState?.connected && wpState.is_leader) {
        sendControlRef.current.mutate({ action: 'play', pos_ms: 0, paused: false });
      }
      return;
    }
    const videoEl = videoRef.current;
    const hls = hlsRef.current;
    if (!videoEl) return;
    if (hls) {
      if (forceReload || (typeof hls.latency === 'number' && hls.latency > 4.5)) {
        hls.startLoad(-1);
      }
      if (typeof hls.liveSyncPosition === 'number' && Number.isFinite(hls.liveSyncPosition)) {
        videoEl.currentTime = hls.liveSyncPosition;
      } else if (videoEl.seekable && videoEl.seekable.length > 0) {
        videoEl.currentTime = Math.max(0, videoEl.seekable.end(videoEl.seekable.length - 1) - 0.35);
      }
    } else if (videoEl.seekable && videoEl.seekable.length > 0) {
      videoEl.currentTime = Math.max(0, videoEl.seekable.end(videoEl.seekable.length - 1) - 0.35);
    }
    videoEl.play().catch(() => { });
  }, [mpvEmbeddedActive, wpState?.connected, wpState?.is_leader]);

  const handleTogglePlay = useCallback(() => {
    if (isWpGuest) return;
    bumpHud();
    if (castSessionRef.current?.active) {
      castMirrorRef.current?.toggle();
      return;
    }
    if (mpvEmbeddedActive) {
      const nextPaused = isPlaying;
      mpvPlayingRef.current = !nextPaused;
      setIsPlaying(!nextPaused);
      scenaClient.sendTwitchMpvCommand('pause', nextPaused).catch(() => { });
      if (!nextPaused) {
        scenaClient.sendTwitchMpvCommand('reload').catch(() => { });
      }
      if (wpState?.connected && wpState.is_leader) {
        sendControlRef.current.mutate({
          action: nextPaused ? 'pause' : 'play',
          pos_ms: 0,
          paused: nextPaused,
        });
      }
      return;
    }
    if (useYouTubeIframe) {
      const nextPaused = !ytPausedRef.current;
      ytPausedRef.current = nextPaused;
      setIsPlaying(!nextPaused);
      sendYtBridgeCommand({ cmd: nextPaused ? 'pause' : 'play', paused: nextPaused });
      return;
    }
    const videoEl = videoRef.current;
    if (!videoEl) return;
    if (videoEl.paused) {
      if (streamQuery.data?.isLive) {
        const pausedMs = pausedAtRef.current ? Date.now() - pausedAtRef.current : 0;
        pausedAtRef.current = 0;
        snapToLiveEdge(pausedMs > 3500);
      } else {
        videoEl.play().catch(() => { });
      }
    } else {
      if (streamQuery.data?.isLive) {
        pausedAtRef.current = Date.now();
      }
      videoEl.pause();
    }
  }, [bumpHud, isPlaying, isWpGuest, mpvEmbeddedActive, snapToLiveEdge, streamQuery.data?.isLive, useYouTubeIframe, sendYtBridgeCommand, wpState?.connected, wpState?.is_leader]);

  const handleVideoStageClick = useCallback(() => {
    if (isMiniMode) return;
    if (isFullscreen) {
      if (hudVisible) {
        if (hudTimerRef.current !== null) {
          window.clearTimeout(hudTimerRef.current);
          hudTimerRef.current = null;
        }
        hudHoveringControlsRef.current = false;
        setHudVisible(false);
      } else {
        hudHoveringControlsRef.current = false;
        bumpHud(3000);
      }
      return;
    }
    if (!isWpGuest) {
      handleTogglePlay();
    }
  }, [bumpHud, handleTogglePlay, hudVisible, isFullscreen, isMiniMode, isWpGuest]);

  const handleSeekRelative = useCallback(
    (deltaSec: number) => {
      if (isWpGuest) return;
      bumpHud();
      if (castSessionRef.current?.active) {
        castMirrorRef.current?.seekBy(deltaSec);
        return;
      }
      if (useYouTubeIframe) {
        if (streamQuery.data?.isLive) return;
        const dur = duration || Number(streamQuery.data?.durationSec || 0) || 0;
        const next = Math.max(0, dur > 0 ? Math.min(dur, ytTimeRef.current + deltaSec) : ytTimeRef.current + deltaSec);
        ytTimeRef.current = next;
        ytTimeAtRef.current = Date.now();
        setCurrentTime(next);
        sendYtBridgeCommand({ cmd: 'seek', sec: next, forceSeek: true });
      } else {
        const videoEl = videoRef.current;
        if (!videoEl) return;
        if (streamQuery.data?.isLive) {
          if (!videoEl.seekable || videoEl.seekable.length === 0) return;
          const minS = videoEl.seekable.start(0);
          const maxS = Math.max(minS, videoEl.seekable.end(videoEl.seekable.length - 1) - 0.35);
          if (maxS - minS < 2) return;
          const next = Math.max(minS, Math.min(maxS, (videoEl.currentTime || maxS) + deltaSec));
          videoEl.currentTime = next;
          setCurrentTime(next);
        } else {
          const dur = Number.isFinite(videoEl.duration) && videoEl.duration > 0 ? videoEl.duration : duration || 0;
          const next = Math.max(0, dur > 0 ? Math.min(dur, videoEl.currentTime + deltaSec) : videoEl.currentTime + deltaSec);
          videoEl.currentTime = next;
          if (audioRef.current && streamType === 'split') {
            audioRef.current.currentTime = next;
          }
          setCurrentTime(next);
        }
      }

      if (
        (deltaSec < 0 && seekAccumRef.current < 0) ||
        (deltaSec > 0 && seekAccumRef.current > 0)
      ) {
        seekAccumRef.current += deltaSec;
      } else {
        seekAccumRef.current = deltaSec;
      }
      const tot = seekAccumRef.current;
      setSeekFeedback(tot < 0 ? `« ${tot}s` : `+${tot}s »`);
      if (seekFeedbackTimerRef.current !== null) {
        window.clearTimeout(seekFeedbackTimerRef.current);
      }
      seekFeedbackTimerRef.current = window.setTimeout(() => {
        seekAccumRef.current = 0;
        setSeekFeedback('');
      }, 950);
    },
    [bumpHud, duration, isWpGuest, streamQuery.data?.durationSec, streamQuery.data?.isLive, streamType, useYouTubeIframe, sendYtBridgeCommand]
  );

  // Mantieni lo schermo acceso su Android mentre il player è attivo
  useEffect(() => {
    void setNativeKeepScreenOn(isPlayerRoute);
    return () => {
      void setNativeKeepScreenOn(false);
    };
  }, [isPlayerRoute]);

  // Fullscreen & scorciatoie tastiera (attive solo quando si è sulla pagina /player)
  useEffect(() => {
    const onFsChange = () => {
      hudHoveringControlsRef.current = false;
      const inFs = Boolean(document.fullscreenElement);
      setIsFullscreen(inFs);
      if (inFs && typeof window !== 'undefined' && window.innerWidth <= 1080) {
        setShowTwitchChat(false);
      }
      void setNativeFullscreen(inFs, inFs);
      bumpHud();
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (!isPlayerRoute) return;
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'd') {
        e.preventDefault();
        setDiagOpen((v) => !v);
        return;
      }
      if (e.altKey) return;
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (!useYouTubeIframe && !videoRef.current) return;
      if (e.code === 'Space' || e.key.toLowerCase() === 'k') {
        e.preventDefault();
        if (!isWpGuest) handleTogglePlay();
      } else if (e.key.toLowerCase() === 'm' && (!useYouTubeIframe || isWpGuest)) {
        setMuted(!muted);
        bumpHud();
      } else if (e.key.toLowerCase() === 'f') {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => { });
        else frameRef.current?.requestFullscreen().catch(() => { });
      } else if (e.key.toLowerCase() === 'p') {
        e.preventDefault();
        void handleTogglePip();
      } else if (e.key === 'ArrowRight' || e.key.toLowerCase() === 'l') {
        e.preventDefault();
        if (!isWpGuest) handleSeekRelative(streamQuery.data?.isLive ? 10 : 30);
      } else if (e.key === 'ArrowLeft' || e.key.toLowerCase() === 'j') {
        e.preventDefault();
        if (!isWpGuest) handleSeekRelative(-10);
      } else if (isWpGuest && (/^[0-9]$/.test(e.key) || e.key === 'Home' || e.key === 'End')) {
        e.preventDefault();
      }
    };
    document.addEventListener('fullscreenchange', onFsChange);
    window.addEventListener('keydown', onKeyDown);

    const onRemoteFs = (ev: Event) => {
      const mode = String((ev as CustomEvent)?.detail?.mode || 'toggle').toLowerCase();
      if (mode === 'exit') {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => { });
        else window.scena?.setWindowFullscreen?.(false).catch(() => { });
      } else if (mode === 'enter') {
        if (!document.fullscreenElement) {
          const el = frameRef.current;
          if (el) {
            el.requestFullscreen().catch(() => {
              window.scena?.setWindowFullscreen?.(true).catch(() => { });
            });
          } else {
            window.scena?.setWindowFullscreen?.(true).catch(() => { });
          }
        }
      } else {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => { });
        else
          frameRef.current?.requestFullscreen().catch(() => {
            window.scena?.setWindowFullscreen?.(true).catch(() => { });
          });
      }
    };

    const onRemotePlayback = (ev: Event) => {
      if (isWpGuest) return;
      const mode = String((ev as CustomEvent)?.detail?.mode || 'toggle').toLowerCase();
      if (mode === 'toggle') {
        handleTogglePlay();
      } else if (mode === 'pause') {
        if (useYouTubeIframe) sendYtBridgeCommand({ cmd: 'pause', paused: true });
        else videoRef.current?.pause();
      } else if (mode === 'play') {
        if (useYouTubeIframe) sendYtBridgeCommand({ cmd: 'play', paused: false });
        else videoRef.current?.play().catch(() => { });
      }
    };

    window.addEventListener('scena:remote-fullscreen', onRemoteFs);
    window.addEventListener('scena:remote-playback', onRemotePlayback);

    let autoFsTimer: number | null = null;
    if (isPlayerRoute && window.__scenaAutoFullscreen) {
      window.__scenaAutoFullscreen = false;
      autoFsTimer = window.setTimeout(() => {
        if (!document.fullscreenElement) {
          frameRef.current?.requestFullscreen().catch(() => {
            window.scena?.setWindowFullscreen?.(true).catch(() => { });
          });
        }
      }, 450);
    }

    return () => {
      if (autoFsTimer !== null) window.clearTimeout(autoFsTimer);
      document.removeEventListener('fullscreenchange', onFsChange);
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('scena:remote-fullscreen', onRemoteFs);
      window.removeEventListener('scena:remote-playback', onRemotePlayback);
    };
  }, [
    bumpHud,
    handleSeekRelative,
    handleTogglePip,
    handleTogglePlay,
    isPlayerRoute,
    isWpGuest,
    muted,
    setMuted,
    streamQuery.data?.isLive,
    useYouTubeIframe,
    sendYtBridgeCommand,
    target?.mediaId,
  ]);

  // Ascolta l'uscita dal PiP nativo di Chromium per YouTube (stesso <video>, sincronizzazione già nativa!)
  useEffect(() => {
    const off = window.scena?.youtube?.onPipClosed?.((payload) => {
      setIsPip(false);
      const sec =
        typeof payload?.time === 'number' && Number.isFinite(payload.time) && payload.time >= 0
          ? payload.time
          : -1;
      if (sec >= 0) {
        ytTimeRef.current = sec;
        ytTimeAtRef.current = Date.now();
        setCurrentTime(sec);
      }
      if (typeof payload?.paused === 'boolean') {
        ytPausedRef.current = payload.paused;
        setIsPlaying(!payload.paused);
      }
      if (!isPlayerRoute && playerExitBehavior === 'system_pip' && payload?.paused) {
        closePlayback();
        return;
      }
      if (payload?.restore && !isPlayerRoute && (activePlayerUrl || target)) {
        navigate(activePlayerUrl || buildPlayerUrl(target!));
      }
    });
    return () => {
      off?.();
    };
  }, [
    activePlayerUrl,
    closePlayback,
    isPlayerRoute,
    navigate,
    playerExitBehavior,
    target,
  ]);

  // Chiude silenziosamente eventuale finestra PiP YouTube quando cambia video
  useEffect(() => {
    return () => {
      window.scena?.youtube?.closePipWindow?.({ silent: true }).catch(() => { });
    };
  }, [target?.source, target?.mediaId]);

  // Drag del mini-player con salvataggio posizione
  const handleMiniDragStart = (e: ReactPointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest('button')) return;
    const shell = e.currentTarget.closest(`.${styles.miniPlayerShell}`) as HTMLElement | null;
    if (!shell) return;
    const rect = shell.getBoundingClientRect();
    dragStateRef.current = {
      active: true,
      offsetX: e.clientX - rect.left,
      offsetY: e.clientY - rect.top,
      moved: false,
    };
    const onMove = (ev: PointerEvent) => {
      if (!dragStateRef.current.active) return;
      dragStateRef.current.moved = true;
      const next = clampMiniPosition(
        ev.clientX - dragStateRef.current.offsetX,
        ev.clientY - dragStateRef.current.offsetY
      );
      setMiniPlayerPos(next);
    };
    const onUp = () => {
      dragStateRef.current.active = false;
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  const allYtComments = useMemo(() => {
    const remote = ytCommentsQuery.data?.comments || [];
    const seen = new Set<string>();
    const merged: IYouTubeComment[] = [];
    for (const c of [...localComments, ...remote]) {
      if (!c || seen.has(c.id) || deletedCommentIds[c.id]) continue;
      seen.add(c.id);
      merged.push(c);
    }
    return merged;
  }, [localComments, ytCommentsQuery.data?.comments, deletedCommentIds]);

  const nextEpisodeTarget = useMemo(() => {
    if (!target) return null;
    if (target.source === 'anime') {
      const eps = animeEpisodesQuery.data?.episodes || [];
      if (eps.length < 2) return null;
      const curNum = target.episodeNumber || 1;
      const curIdx = eps.findIndex((e) => e.number === curNum);
      const nextEp = curIdx >= 0 && curIdx + 1 < eps.length ? eps[curIdx + 1] : null;
      if (!nextEp) return null;
      return {
        label: `Episodio ${nextEp.number}${nextEp.title ? ` · ${nextEp.title}` : ''}`,
        url: buildPlayerUrl({ ...target, episodeNumber: nextEp.number, mediaId: `${target.slug || target.mediaId.split(':')[0]}:${nextEp.number}`, startPosSec: 0 }),
      };
    }
    if (target.source === 'movies_tv' && scDetailQuery.data?.title?.type === 'tv') {
      const eps = scDetailQuery.data.title.episodes || [];
      if (eps.length < 2) return null;
      const sn = target.seasonNumber || scDetailQuery.data.title.current_season || 1;
      const curIdx = eps.findIndex((e) => e.id === target.episodeId || e.number === target.episodeNumber);
      const nextEp = curIdx >= 0 && curIdx + 1 < eps.length ? eps[curIdx + 1] : null;
      if (!nextEp) return null;
      return {
        label: `S${String(sn).padStart(2, '0')} E${String(nextEp.number).padStart(2, '0')}${nextEp.name ? ` · ${nextEp.name}` : ''}`,
        url: buildPlayerUrl({ ...target, mediaType: 'tv', seasonNumber: sn, episodeId: nextEp.id, episodeNumber: nextEp.number, subtitle: `S${String(sn).padStart(2, '0')} E${String(nextEp.number).padStart(2, '0')} · ${nextEp.name}`, startPosSec: 0 }),
      };
    }
    return null;
  }, [target, animeEpisodesQuery.data?.episodes, scDetailQuery.data?.title]);

  const isMultiEpisodeContent = Boolean(
    target && ((target.source === 'anime' && (animeEpisodesQuery.data?.episodes.length || 0) > 1) || (target.source === 'movies_tv' && scDetailQuery.data?.title?.type === 'tv'))
  );

  const handleToggleAutoNext = () => {
    setAutoNextEnabled((prev) => {
      const next = !prev;
      try { window.localStorage.setItem('scena_player_autonext_v1', next ? '1' : '0'); } catch { }
      if (!next) setAutoNextCountdown(null);
      return next;
    });
  };

  const isCasting = Boolean(castSession?.active);
  const castMirror = useCastMirror(castSession, Boolean(streamQuery.data?.isLive), castStartAtRef, setCastSession);
  castMirrorRef.current = castMirror;
  const castDuration = castMirror.state?.duration_sec || duration || Number(streamQuery.data?.durationSec || 0);
  useEffect(() => {
    if (!isCasting) return;
    const { position, state } = castMirror;
    if (position != null && !streamQuery.data?.isLive) {
      castPositionRef.current = position;
      setCurrentTime(position);
    }
    if (state?.duration_sec) setDuration(state.duration_sec);
    if (state?.status === 'playing' || state?.status === 'paused') setIsPlaying(state.status === 'playing');
  }, [isCasting, castMirror.position, castMirror.state]);

  useEffect(() => {
    if (!isCasting) return undefined;
    const videoEl = videoRef.current;
    const audioEl = audioRef.current;
    const wasMuted = Boolean(videoEl?.muted);
    if (videoEl && !castStartAtRef.current) castStartAtRef.current = videoEl.currentTime || 0;
    if (useYouTubeIframe) castStartAtRef.current = ytTimeRef.current || 0;
    castPositionRef.current = 0;
    const hold = () => {
      if (videoEl) {
        videoEl.muted = true;
        if (!videoEl.paused) videoEl.pause();
      }
      audioEl?.pause();
      if (mpvEmbeddedActiveRef.current) {
        mpvPlayingRef.current = false;
        scenaClient.sendTwitchMpvCommand('pause', true).catch(() => { });
      }
    };
    hold();
    videoEl?.addEventListener('play', hold);
    const timer = window.setInterval(hold, 1500);
    // Allinea il player nascosto alla TV, cosi' la cronologia salva il punto giusto
    const sync = window.setInterval(() => {
      const pos = castPositionRef.current;
      if (videoEl && pos > 3 && !wpState?.connected && !streamQuery.data?.isLive) videoEl.currentTime = pos;
    }, 15_000);
    return () => {
      window.clearInterval(timer);
      window.clearInterval(sync);
      videoEl?.removeEventListener('play', hold);
      castStartAtRef.current = 0;
      if (!videoEl) return;
      videoEl.muted = wasMuted;
      if (streamQuery.data?.isLive) videoEl.play().catch(() => { });
      else if (castPositionRef.current > 3) videoEl.currentTime = castPositionRef.current;
    };
  }, [isCasting, currentTargetIdentityKey, effectiveUrl, mpvEmbeddedActive]);

  useEffect(() => {
    const videoEl = videoRef.current;
    if (!videoEl || useYouTubeIframe) return;
    const onEnded = () => {
      if (!autoNextEnabled || !nextEpisodeTarget || isWpGuest || isMiniMode || document.visibilityState !== 'visible') return;
      setAutoNextCountdown(8);
    };
    const onPlayOrSeek = () => setAutoNextCountdown((cur) => (cur !== null ? null : cur));
    videoEl.addEventListener('ended', onEnded);
    videoEl.addEventListener('play', onPlayOrSeek);
    videoEl.addEventListener('seeking', onPlayOrSeek);
    return () => {
      videoEl.removeEventListener('ended', onEnded);
      videoEl.removeEventListener('play', onPlayOrSeek);
      videoEl.removeEventListener('seeking', onPlayOrSeek);
    };
  }, [autoNextEnabled, nextEpisodeTarget, isWpGuest, isMiniMode, useYouTubeIframe]);

  useEffect(() => {
    if (autoNextCountdown === null) return;
    if (!nextEpisodeTarget || !autoNextEnabled || isWpGuest) { setAutoNextCountdown(null); return; }
    if (autoNextCountdown <= 0) { const dest = nextEpisodeTarget.url; setAutoNextCountdown(null); navigate(dest); return; }
    const t = window.setTimeout(() => setAutoNextCountdown((prev) => (prev !== null ? prev - 1 : null)), 1000);
    return () => window.clearTimeout(t);
  }, [autoNextCountdown, nextEpisodeTarget, autoNextEnabled, isWpGuest, navigate]);

  const originalContentShareUrl = useMemo(() => {
    if (!target) return '';
    if (target.source === 'youtube') {
      return `https://www.youtube.com/watch?v=${encodeURIComponent(target.mediaId)}`;
    }
    if (target.source === 'twitch') {
      return target.vodId
        ? `https://www.twitch.tv/videos/${encodeURIComponent(target.vodId)}`
        : `https://www.twitch.tv/${encodeURIComponent(target.mediaId)}`;
    }
    if (target.source === 'anime') {
      const slug = target.slug || target.mediaId.split(':')[0];
      return `https://animeunion.tv/anime/${encodeURIComponent(slug)}`;
    }
    if (target.source === 'movies_tv') {
      const domain = (streamQuery.data?.resolvedDomain || scDetailQuery.data?.domain || 'streamingcommunityz.racing')
        .replace(/^https?:\/\//i, '')
        .replace(/\/+$/, '');
      const cleanId = target.mediaId.split(':')[0];
      const slug = target.slug || scDetailQuery.data?.title?.slug || '';
      const base = slug
        ? `https://${domain}/it/titles/${encodeURIComponent(cleanId)}-${encodeURIComponent(slug)}`
        : `https://${domain}/it/titles/${encodeURIComponent(cleanId)}`;
      const isTv = target.mediaType === 'tv' || scDetailQuery.data?.title?.type === 'tv';
      const sn = target.seasonNumber || scDetailQuery.data?.title?.current_season;
      return isTv && sn ? `${base}/season-${sn}` : base;
    }
    return '';
  }, [target, streamQuery.data?.resolvedDomain, scDetailQuery.data?.domain, scDetailQuery.data?.title?.slug, scDetailQuery.data?.title?.type, scDetailQuery.data?.title?.current_season]);

  const handleShareOriginalLink = async () => {
    if (!originalContentShareUrl) return;
    try {
      if (window.scena?.copyText) await window.scena.copyText(originalContentShareUrl);
      else await navigator.clipboard.writeText(originalContentShareUrl);
      setShareCopied(true);
      window.setTimeout(() => setShareCopied(false), 2000);
    } catch { }
  };

  const isIntroSkipSource = Boolean(target && (target.source === 'anime' || target.source === 'movies_tv' || (target.source === 'youtube' && !streamQuery.data?.isLive)));
  const isSponsorSkipSource = Boolean(target && target.source === 'youtube' && !streamQuery.data?.isLive);

  const handleToggleIntroSkip = () => {
    setIntroSkipEnabled((prev) => {
      const next = !prev;
      try { window.localStorage.setItem('scena_player_intro_skip_v1', next ? '1' : '0'); } catch { }
      return next;
    });
  };

  const handleToggleSponsorSkip = () => {
    setSponsorSkipEnabled((prev) => {
      const next = !prev;
      try { window.localStorage.setItem('scena_player_sponsor_skip_v1', next ? '1' : '0'); } catch { }
      return next;
    });
  };

  const seekPlayerTo = useCallback(
    (targetSec: number) => {
      const sec = Math.max(0, targetSec);
      if (castSessionRef.current?.active) {
        castMirrorRef.current?.seek(sec);
        return;
      }
      if (useYouTubeIframe) {
        ytTimeRef.current = sec;
        ytTimeAtRef.current = Date.now();
        setCurrentTime(sec);
        sendYtBridgeCommand({ cmd: 'seek', sec, forceSeek: true });
      } else if (videoRef.current) {
        videoRef.current.currentTime = sec;
        if (audioRef.current && streamType === 'split') {
          audioRef.current.currentTime = sec;
        }
        setCurrentTime(sec);
      }
    },
    [useYouTubeIframe, sendYtBridgeCommand, streamType]
  );

  // Carica segmenti SponsorBlock (YouTube), AniSkip (Anime) o IntroDB/TheIntroDB (Film & Serie TV)
  useEffect(() => {
    if (!target || streamQuery.data?.isLive) {
      setSkipSegments([]);
      return;
    }
    if (target.source !== 'youtube' && target.source !== 'anime' && target.source !== 'movies_tv') {
      setSkipSegments([]);
      return;
    }
    if (target.source === 'movies_tv' && scDetailQuery.data?.title?.type === 'tv' && !target.episodeId) {
      return;
    }

    let alive = true;
    const isTv =
      target.source === 'movies_tv' &&
      (target.mediaType === 'tv' || scDetailQuery.data?.title?.type === 'tv' || Boolean(target.episodeId || target.episodeNumber));
    const resolvedTitle =
      target.source === 'anime'
        ? target.title || streamQuery.data?.title || ''
        : target.source === 'movies_tv'
          ? scDetailQuery.data?.title?.name || target.title
          : streamQuery.data?.title || target.title;
    const seasonNum = isTv ? (target.seasonNumber || scDetailQuery.data?.title?.current_season || 1) : undefined;
    const epNum = target.source === 'anime' || isTv ? (target.episodeNumber || 1) : undefined;
    const effDur = duration > 0 ? Math.round(duration) : Number(streamQuery.data?.durationSec || 0);

    scenaClient
      .getSkipSegments({
        source: target.source,
        mediaId: target.source === 'movies_tv' ? target.mediaId.split(':')[0] : target.mediaId,
        title: resolvedTitle,
        season: seasonNum,
        episode: epNum,
        duration: effDur,
      })
      .then((res) => {
        if (!alive) return;
        const nextSegs = Array.isArray(res?.segments) ? res.segments : [];
        if (nextSegs.length > 0) {
          setSkipSegments(nextSegs);
        } else if (target.source !== 'anime') {
          setSkipSegments([]);
        }
      })
      .catch(() => {
        if (alive && target.source !== 'anime') setSkipSegments([]);
      });

    return () => {
      alive = false;
    };
  }, [
    target?.source,
    target?.mediaId,
    target?.episodeId,
    target?.episodeNumber,
    target?.seasonNumber,
    target?.title,
    streamQuery.data?.isLive,
    streamQuery.data?.title,
    streamQuery.data?.durationSec,
    scDetailQuery.data?.title?.name,
    scDetailQuery.data?.title?.type,
    scDetailQuery.data?.title?.current_season,
    duration > 0 ? Math.round(duration / 5) * 5 : 0,
  ]);

  const activeSkipSegment = useMemo(() => {
    if (skipSegments.length === 0 || currentTime < 0) return null;
    return skipSegments.find((s) => currentTime >= s.start && currentTime < s.end - 0.35) || null;
  }, [skipSegments, currentTime]);

  const hasVerifiedIntroSeg = useMemo(
    () => skipSegments.some((s) => s.verified && (s.category === 'intro' || s.category === 'recap')),
    [skipSegments]
  );

  // Auto-skip intelligente (solo su segmenti verificati da SponsorBlock / AniSkip / IntroDB; disattivato per guest WP)
  useEffect(() => {
    if (!activeSkipSegment || !activeSkipSegment.verified || isWpGuest || resumePromptSec !== null) return;
    if (useYouTubeIframe && !ytReadyRef.current) return;
    const isIntroCat = ['intro', 'recap', 'preview'].includes(activeSkipSegment.category);
    const isAnimeOutro = target?.source === 'anime' && activeSkipSegment.category === 'outro';
    const isSponsorCat = ['sponsor', 'selfpromo', 'interaction', 'music_offtopic'].includes(activeSkipSegment.category);
    const shouldAuto =
      target?.source === 'youtube'
        ? (isIntroCat && introSkipEnabled) || (isSponsorCat && sponsorSkipEnabled)
        : (isIntroCat || isAnimeOutro) && introSkipEnabled;
    if (!shouldAuto) return;
    if (skippedSegIdsRef.current.has(activeSkipSegment.id)) return;

    skippedSegIdsRef.current.add(activeSkipSegment.id);
    const fromSec = activeSkipSegment.start;
    const jumpTo = activeSkipSegment.end;
    seekPlayerTo(jumpTo);

    setSkipUndoToast({ label: `${activeSkipSegment.label} saltato`, fromSec });
    if (skipUndoTimerRef.current !== null) window.clearTimeout(skipUndoTimerRef.current);
    skipUndoTimerRef.current = window.setTimeout(() => {
      setSkipUndoToast(null);
    }, 5200);
  }, [activeSkipSegment, isWpGuest, resumePromptSec, target?.source, sponsorSkipEnabled, introSkipEnabled, seekPlayerTo]);

  // Sincronizza configurazione e segmenti Skip verso l'iframe YouTube (timeline nativa + auto-skip diretto)
  useEffect(() => {
    if (!useYouTubeIframe || target?.source !== 'youtube') return;
    const payload = {
      scenaYtSkipConfig: true,
      videoId: target.mediaId,
      segments: skipSegments,
      introSkipEnabled,
      sponsorSkipEnabled,
      isWpGuest,
    };
    try {
      (window as unknown as { __scenaYtSkipConfig?: unknown }).__scenaYtSkipConfig = payload;
      ytIframeRef.current?.contentWindow?.postMessage(payload, '*');
    } catch { }
  }, [useYouTubeIframe, target?.source, target?.mediaId, skipSegments, introSkipEnabled, sponsorSkipEnabled, isWpGuest]);

  // Ascolta gli eventi di skip eseguiti direttamente dentro l'iframe YouTube per mostrare il toast Annulla
  useEffect(() => {
    if (!useYouTubeIframe) return;
    const onYtSkipMsg = (ev: MessageEvent) => {
      const d = ev?.data;
      if (!d || typeof d !== 'object' || !d.scenaYtSkip) return;
      if (d.id) skippedSegIdsRef.current.add(String(d.id));
      const fromSec = Number(d.fromSec || 0);
      const label = String(d.label || 'Segmento');
      setSkipUndoToast({ label: `${label} saltato`, fromSec });
      if (skipUndoTimerRef.current !== null) window.clearTimeout(skipUndoTimerRef.current);
      skipUndoTimerRef.current = window.setTimeout(() => {
        setSkipUndoToast(null);
      }, 5200);
    };
    window.addEventListener('message', onYtSkipMsg);
    return () => window.removeEventListener('message', onYtSkipMsg);
  }, [useYouTubeIframe]);

  useEffect(() => {
    return () => {
      if (skipUndoTimerRef.current !== null) window.clearTimeout(skipUndoTimerRef.current);
    };
  }, []);

  // Fallback manuale intelligente (+1:30 anime / +1:00 serie TV) quando il DB non ha i timestamp esatti di quell'episodio
  const manualFallbackIntroSec = useMemo(() => {
    if (!target || isWpGuest || hasVerifiedIntroSeg || manualIntroDismissed || !introSkipEnabled) return 0;
    if (target.source === 'anime' && currentTime >= 2 && currentTime <= 360) return 90;
    const isTv = target.source === 'movies_tv' && (target.mediaType === 'tv' || scDetailQuery.data?.title?.type === 'tv');
    if (isTv && currentTime >= 2 && currentTime <= 240) return 60;
    return 0;
  }, [target, isWpGuest, hasVerifiedIntroSeg, manualIntroDismissed, introSkipEnabled, currentTime, scDetailQuery.data?.title?.type]);

  // Apri automaticamente la chat laterale WatchParty quando ci si connette a una stanza
  useEffect(() => {
    const connected = Boolean(wpState?.connected);
    if (connected && !wpWasConnectedRef.current) {
      setShowWpChat(true);
      setWpUnreadCount(0);
    }
    wpWasConnectedRef.current = connected;
  }, [wpState?.connected]);

  // Auto-scroll chat WatchParty e contatore messaggi non letti quando chiusa
  useEffect(() => {
    const msgs = wpState?.chat_messages || [];
    const prevCount = wpPrevMsgCountRef.current;
    wpPrevMsgCountRef.current = msgs.length;
    if (showWpChat) {
      setWpUnreadCount(0);
      const el = wpChatListRef.current;
      if (el) {
        el.scrollTop = el.scrollHeight;
      }
    } else if (msgs.length > prevCount) {
      setWpUnreadCount((c) => c + (msgs.length - prevCount));
    }
  }, [wpState?.chat_messages, showWpChat]);

  const isTwitchLiveEarly = target?.source === 'twitch' && !target?.vodId;
  const useTwitchWebview = Boolean(isElectronDesktop() && isTwitchLiveEarly && target?.mediaId);
  const twitchWebviewRef = useRef<
    (HTMLElement & {
      send?: (channel: string, ...args: unknown[]) => void;
      setAudioMuted?: (isMuted: boolean) => void;
    }) | null
  >(null);

  const twitchAudioEchoRef = useRef<{ volume: number; muted: boolean; ts: number } | null>(null);

  useEffect(() => {
    if (!useTwitchWebview) return;
    const wv = twitchWebviewRef.current;
    if (!wv) return;
    const echo = twitchAudioEchoRef.current;
    if (
      echo &&
      Date.now() - echo.ts < 350 &&
      Math.abs(echo.volume - Number(volume)) < 0.01 &&
      echo.muted === Boolean(muted)
    ) {
      return;
    }
    const syncAudio = () => {
      try {
        const effMuted = Boolean(muted) || Number(volume) <= 0;
        wv.setAudioMuted?.(effMuted);
        wv.send?.('scena:twitch-audio', { volume: Number(volume), muted: Boolean(muted) });
      } catch {
        // webview non ancora pronta
      }
    };
    syncAudio();
    const onReady = () => syncAudio();
    wv.addEventListener('dom-ready', onReady);
    return () => {
      wv.removeEventListener('dom-ready', onReady);
    };
  }, [useTwitchWebview, volume, muted, target?.mediaId]);

  useEffect(() => {
    if (!useTwitchWebview) return;
    const wv = twitchWebviewRef.current;
    if (!wv) return;
    const onIpcMessage = (ev: Event) => {
      const e = ev as Event & { channel?: string; args?: unknown[] };
      if (e.channel !== 'scena:twitch-audio-changed') return;
      const p = e.args?.[0] as { volume?: number; muted?: boolean } | undefined;
      if (!p) return;
      const nextVol = typeof p.volume === 'number' && Number.isFinite(p.volume)
        ? Math.max(0, Math.min(1, p.volume))
        : Number(volume);
      const nextMuted = typeof p.muted === 'boolean' ? p.muted : Boolean(muted);
      twitchAudioEchoRef.current = { volume: nextVol, muted: nextMuted, ts: Date.now() };
      try {
        wv.setAudioMuted?.(nextMuted || nextVol <= 0);
      } catch {
        // ignora
      }
      const st = usePlayerUiStore.getState();
      if (Math.abs(st.volume - nextVol) > 0.005) st.setVolume(nextVol);
      if (st.muted !== nextMuted) st.setMuted(nextMuted);
    };
    wv.addEventListener('ipc-message', onIpcMessage);
    return () => {
      wv.removeEventListener('ipc-message', onIpcMessage);
    };
  }, [useTwitchWebview, target?.mediaId]);
  const twitchLoginLower = target?.source === 'twitch' ? target.mediaId.trim().toLowerCase() : '';

  const isTwitchFav = useMemo(() => {
    if (!twitchLoginLower) return false;
    const favs = twitchFavsQuery.data?.favorites || [];
    return favs.some((f) => String(f).trim().toLowerCase() === twitchLoginLower);
  }, [twitchFavsQuery.data?.favorites, twitchLoginLower]);

  const isTwitchFollowed = useMemo(() => {
    if (!twitchLoginLower) return false;
    const streams = twitchFollowedQuery.data?.streams || [];
    return streams.some((s) => String(s.login || '').trim().toLowerCase() === twitchLoginLower);
  }, [twitchFollowedQuery.data?.streams, twitchLoginLower]);

  useEffect(() => {
    const startedIso = streamQuery.data?.twitchStartedAt;
    if (!isTwitchLiveEarly || !startedIso) {
      setLiveUptimeSec(null);
      return;
    }
    const startMs = Date.parse(startedIso);
    if (!Number.isFinite(startMs)) {
      setLiveUptimeSec(null);
      return;
    }
    const tick = () => {
      setLiveUptimeSec(Math.max(0, Math.floor((Date.now() - startMs) / 1000)));
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [isTwitchLiveEarly, streamQuery.data?.twitchStartedAt]);

  const formattedTwitchUptime = useMemo(() => {
    const total = liveUptimeSec !== null ? liveUptimeSec : Math.max(0, Math.floor(currentTime));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  }, [liveUptimeSec, currentTime]);

  useEffect(() => {
    if (target?.source !== 'twitch') {
      setTwixySettingsLoaded(true);
      return;
    }
    let alive = true;
    scenaClient
      .getTwixySettings()
      .then((res) => {
        if (!alive) return;
        if (res?.settings) {
          const lvl = Number(res.settings.turbo_level ?? 1);
          setTwixyTurboLevel(lvl === 2 ? 2 : lvl === 0 ? 0 : 1);
        }
        setTwixySettingsLoaded(true);
      })
      .catch(() => {
        if (alive) setTwixySettingsLoaded(true);
      });
    return () => {
      alive = false;
    };
  }, [target?.source, showTwixySettings]);

  const mpvOverlayBlocked = Boolean(
    castSession?.active ||
    !isPip && (
      showTwixySettings ||
      externalModalBlockingMpv ||
      showCastModal ||
      clipStudioOpen ||
      clipResult ||
      clipError ||
      diagOpen ||
      resumePromptSec !== null ||
      (isMiniMode && playerExitBehavior === 'system_pip')
    )
  );

  // Ferma MPV solo all'unmount reale del player (non durante uno switch Turbo/qualità!)
  useEffect(() => {
    return () => {
      scenaClient.stopTwitchMpv().catch(() => { });
    };
  }, []);

  // Quando cambia canale Twitch (es. da canale A a Tfue), ferma subito il vecchio MPV
  // così non resta mai visibile lo stream precedente mentre il nuovo canale carica.
  const prevTwitchChannelRef = useRef<string>('');
  useEffect(() => {
    const curCh = isElectronDesktop() && isTwitchLiveEarly ? String(target?.mediaId || '').trim().toLowerCase() : '';
    if (prevTwitchChannelRef.current && prevTwitchChannelRef.current !== curCh) {
      setMpvEmbeddedActive(false);
      setMpvNotice(curCh ? 'Cambio canale…' : '');
      scenaClient.stopTwitchMpv().catch(() => { });
    }
    prevTwitchChannelRef.current = curCh;
  }, [isTwitchLiveEarly, target?.mediaId]);

  useEffect(() => {
    if (useTwitchWebview || !isElectronDesktop() || !isTwitchLiveEarly || !target?.mediaId) {
      setMpvEmbeddedActive(false);
      setMpvNotice('');
      setIsPip(false);
      scenaClient.stopTwitchMpv().catch(() => { });
      return;
    }
    const liveStreamUrl = streamQuery.data?.playbackUrl || '';
    if (!twixySettingsLoaded || !liveStreamUrl) {
      return;
    }
    let alive = true;
    setMpvNotice((prev) => (prev && prev.startsWith('MPV ·') ? `MPV · T${twixyTurboLevel}…` : 'Avvio MPV…'));

    const waitForFrameRect = (): Promise<DOMRect | null> =>
      new Promise((resolve) => {
        let attempts = 0;
        const check = () => {
          if (!alive) {
            resolve(null);
            return;
          }
          const r = playerFrameRef.current?.getBoundingClientRect();
          if (r && r.width > 40 && r.height > 40) {
            resolve(r);
            return;
          }
          attempts += 1;
          if (attempts >= 20) {
            resolve(r || null);
            return;
          }
          window.requestAnimationFrame(check);
        };
        window.requestAnimationFrame(check);
      });

    const startEmbedded = async () => {
      try {
        const [handleRes, rect] = await Promise.all([
          window.scena?.getNativeWindowHandle?.(),
          waitForFrameRect(),
        ]);
        if (!alive) return;
        const dpr = window.devicePixelRatio || handleRes?.dpr || 1;
        const miniTopReserve = isMiniMode ? 34 : 0;
        const x = rect && rect.width > 40 ? Math.round(rect.left * dpr) : 0;
        const y = rect && rect.height > 40 ? Math.round((rect.top + miniTopReserve) * dpr) : 0;
        const width = rect && rect.width > 40 ? Math.round(rect.width * dpr) : 854;
        const height = rect && rect.height > 40 ? Math.max(1, Math.round(Math.max(0, rect.height - miniTopReserve) * dpr)) : 480;
        const res = await scenaClient.launchTwitchMpv({
          channel: target.mediaId,
          quality: preferredTwitchQuality || streamQuery.data?.activeQualityValue || '',
          stream_url: liveStreamUrl,
          display_name: streamQuery.data?.twitchDisplayName || target.mediaId,
          parent_hwnd: handleRes?.ok ? handleRes.hwnd : 0,
          x,
          y,
          width,
          height,
          volume: Math.round(volumeRef.current * 100),
          muted: mutedRef.current,
          paused: Boolean(target?.startPaused),
        });
        if (!alive || (res as { cancelled?: boolean })?.cancelled) {
          return;
        }
        const initialPlaying = !Boolean(target?.startPaused);
        mpvPlayingRef.current = initialPlaying;
        setMpvEmbeddedActive(Boolean(res.embedded));
        setIsPlaying(initialPlaying);
        setMpvNotice(res.embedded ? `MPV · T${res.turbo_level}` : `MPV Esterno · T${res.turbo_level}`);
      } catch (err) {
        if (!alive) return;
        setMpvEmbeddedActive(false);
        const msg = err instanceof Error ? err.message : 'MPV non disponibile.';
        setMpvNotice(msg);
        setPlaybackError(msg);
      }
    };

    void startEmbedded();
    return () => {
      alive = false;
    };
  }, [
    twixySettingsLoaded,
    isTwitchLiveEarly,
    target?.mediaId,
    target?.startPaused,
    streamQuery.data?.playbackUrl,
    streamQuery.data?.activeQualityValue,
    streamQuery.data?.twitchDisplayName,
    preferredTwitchQuality,
    twixyTurboLevel,
    twitchPlaybackProfile,
  ]);

  // Sincronizza al pixel posizione/dimensione e visibilità della finestra figlia MPV con .playerFrame
  useEffect(() => {
    if (!mpvEmbeddedActive) return;
    let rafId = 0;
    let lastSig = '';

    const pushBounds = () => {
      if (isPip) {
        scenaClient
          .setTwitchMpvBounds({ x: 0, y: 0, width: 1, height: 1, visible: false })
          .then((r) => {
            if (r && r.pip === false) setIsPip(false);
          })
          .catch(() => { });
        return;
      }
      const el = playerFrameRef.current;
      if (!el || mpvOverlayBlocked) {
        if (lastSig !== 'HIDE') {
          lastSig = 'HIDE';
          scenaClient.setTwitchMpvBounds({ x: 0, y: 0, width: 1, height: 1, visible: false }).catch(() => { });
        }
        return;
      }
      const rect = el.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      const topReservePx = isMiniMode ? 34 : 0;
      let bottomReservePx = 0;
      // Fix 4c: con overlayControlsMode attivo (default) bottomReservePx è SEMPRE 0 ->
      // la live non si sposta né ridimensiona mai e i mouse move producono ZERO SetWindowPos sull'HWND di MPV.
      // Se overlayControlsMode viene spento dall'utente, resta attivo il fallback classico.
      if (!overlayControlsMode && isFullscreen && hudVisible) {
        const deckRect = twixyDeckRef.current?.getBoundingClientRect();
        if (deckRect && deckRect.height > 20) {
          const overlap = Math.max(0, Math.min(rect.bottom, deckRect.bottom) - Math.max(rect.top, deckRect.top));
          bottomReservePx = Math.ceil(overlap);
        }
      }
      const x = Math.round(rect.left * dpr);
      const y = Math.round((rect.top + topReservePx) * dpr);
      const width = Math.round(rect.width * dpr);
      const height = Math.max(1, Math.round(Math.max(0, rect.height - topReservePx - bottomReservePx) * dpr));
      const visible = width > 40 && height > 40 && rect.bottom > 0 && rect.top < window.innerHeight;
      const sig = visible ? `${x},${y},${width},${height},1` : 'HIDE';
      if (sig === lastSig) return;
      lastSig = sig;
      scenaClient.setTwitchMpvBounds({ x, y, width, height, visible }).catch(() => { });
    };

    let snapT1 = 0;
    let snapT2 = 0;
    const forcePush = () => {
      lastSig = '';
      pushBounds();
    };
    const schedule = () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      rafId = window.requestAnimationFrame(pushBounds);
    };
    const onWindowResize = () => {
      // Su Windows Snap (mezzo schermo) il layout si assesta in 2-3 step: forza il ricalcolo immediato e post-snap
      lastSig = '';
      schedule();
      if (snapT1) window.clearTimeout(snapT1);
      if (snapT2) window.clearTimeout(snapT2);
      snapT1 = window.setTimeout(forcePush, 60);
      snapT2 = window.setTimeout(forcePush, 200);
    };

    pushBounds();
    const settleT1 = window.setTimeout(forcePush, 80);
    const settleT2 = window.setTimeout(forcePush, 240);
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(onWindowResize) : null;
    if (ro && playerFrameRef.current) ro.observe(playerFrameRef.current);
    window.addEventListener('resize', onWindowResize);
    window.addEventListener('scroll', schedule, true);
    const intervalId = window.setInterval(pushBounds, 180);

    return () => {
      window.clearTimeout(settleT1);
      window.clearTimeout(settleT2);
      if (snapT1) window.clearTimeout(snapT1);
      if (snapT2) window.clearTimeout(snapT2);
      if (rafId) window.cancelAnimationFrame(rafId);
      if (ro) ro.disconnect();
      window.removeEventListener('resize', onWindowResize);
      window.removeEventListener('scroll', schedule, true);
      window.clearInterval(intervalId);
    };
  }, [
    mpvEmbeddedActive,
    mpvOverlayBlocked,
    isPip,
    isMiniMode,
    miniPlayerPos,
    isFullscreen,
    overlayControlsMode,
    overlayControlsMode ? false : hudVisible,
    sidebarExpanded,
    showTwitchChat,
    theaterMode,
  ]);

  // Forza il ricalcolo dei bound MPV appena si passa da /player alla home (o viceversa): il DOM/CSS del mini-player
  // scatta all'istante, ma a volte il primo getBoundingClientRect() dopo il cambio route arriva prima che il
  // browser abbia finito il reflow, lasciando la live nativa a schermo intero sopra la home.
  useEffect(() => {
    console.log('[SCENA-DEBUG] mini-mode effect fired', { mpvEmbeddedActive, isPip, mpvOverlayBlocked, isMiniMode });
    if (!mpvEmbeddedActive || isPip || mpvOverlayBlocked) return;
    const pushNow = () => {
      const el = playerFrameRef.current;
      if (!el) {
        console.log('[SCENA-DEBUG] pushNow: playerFrameRef.current è null');
        return;
      }
      const rect = el.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      const topReservePx = isMiniMode ? 34 : 0;
      const x = Math.round(rect.left * dpr);
      const y = Math.round((rect.top + topReservePx) * dpr);
      const width = Math.round(rect.width * dpr);
      const height = Math.max(1, Math.round(Math.max(0, rect.height - topReservePx) * dpr));
      const visible = width > 40 && height > 40 && rect.bottom > 0 && rect.top < window.innerHeight;
      console.log('[SCENA-DEBUG] pushNow bounds', { x, y, width, height, visible, rect });
      scenaClient
        .setTwitchMpvBounds({ x, y, width, height, visible })
        .then((r) => console.log('[SCENA-DEBUG] setTwitchMpvBounds OK', r))
        .catch((e) => console.log('[SCENA-DEBUG] setTwitchMpvBounds ERRORE', e));
    };
    const ids = [0, 40, 120, 260, 450].map((ms) => window.setTimeout(pushNow, ms));
    return () => {
      ids.forEach((id) => window.clearTimeout(id));
    };
  }, [isMiniMode, mpvEmbeddedActive]);

  // Nasconde subito l'HWND nativo di MPV quando si apre un overlay bloccante (impostazioni Twixy, cast, clip, ecc.):
  // essendo una finestra nativa, resta sempre sopra il contenuto HTML finché non viene ridotta a 1x1/invisibile,
  // quindi qui forziamo più tentativi ravvicinati invece di aspettare il prossimo giro del polling/effect principale.
  useEffect(() => {
    console.log('[SCENA-DEBUG] hide-overlay effect fired', { mpvEmbeddedActive, mpvOverlayBlocked, showTwixySettings });
    if (!mpvEmbeddedActive || !mpvOverlayBlocked) return;
    const hideNow = () => {
      scenaClient
        .setTwitchMpvBounds({ x: 0, y: 0, width: 1, height: 1, visible: false })
        .then((r) => console.log('[SCENA-DEBUG] hideNow OK', r))
        .catch((e) => console.log('[SCENA-DEBUG] hideNow ERRORE', e));
    };
    hideNow();
    const ids = [0, 30, 100, 220].map((ms) => window.setTimeout(hideNow, ms));
    return () => {
      ids.forEach((id) => window.clearTimeout(id));
    };
  }, [mpvEmbeddedActive, mpvOverlayBlocked]);

  const useNativeMpvFsOverlay =
    isElectronDesktop() && mpvEmbeddedActive && isFullscreen && !isMiniMode && !isPip && !mpvOverlayBlocked && overlayControlsMode;

  // Sincronizza BrowserWindow overlay trasparente sopra l'HWND di MPV a schermo intero (senza mai spostare MPV)
  useEffect(() => {
    if (!isElectronDesktop() || !window.scena?.syncMpvOverlay) return;
    if (!useNativeMpvFsOverlay) {
      window.scena.syncMpvOverlay({ active: false }).catch(() => { });
      return;
    }
    const pushOverlay = () => {
      const el = playerFrameRef.current;
      if (!el) return;
      const r = el.getBoundingClientRect();
      window.scena
        ?.syncMpvOverlay?.({
          active: true,
          visible: hudVisible || !isPlaying,
          hideCursor: hideCursorOnIdle,
          bounds: {
            left: Math.round(r.left),
            top: Math.round(r.top),
            bottom: Math.round(r.bottom),
            width: Math.round(r.width),
            height: Math.round(r.height),
          },
          paused: !isPlaying,
          muted,
          volume: Math.round(volume * 100),
          channel: target?.mediaId || '',
          title: streamQuery.data?.title || streamQuery.data?.twitchDisplayName || target?.title || '',
          quality: preferredTwitchQuality || streamQuery.data?.activeQualityValue || '',
          qualities: (streamQuery.data?.explicitQualities || []).map((q) => q.value).filter(Boolean),
          videoFit: twitchVideoFit,
          chatOpen: showTwitchChat,
        })
        .catch(() => { });
    };
    pushOverlay();
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(pushOverlay) : null;
    if (ro && playerFrameRef.current) ro.observe(playerFrameRef.current);
    window.addEventListener('resize', pushOverlay);
    return () => {
      if (ro) ro.disconnect();
      window.removeEventListener('resize', pushOverlay);
    };
  }, [
    useNativeMpvFsOverlay,
    hudVisible,
    hideCursorOnIdle,
    isPlaying,
    muted,
    volume,
    target?.mediaId,
    target?.title,
    streamQuery.data?.title,
    streamQuery.data?.twitchDisplayName,
    streamQuery.data?.activeQualityValue,
    streamQuery.data?.explicitQualities,
    preferredTwitchQuality,
    twitchVideoFit,
    showTwitchChat,
  ]);

  useEffect(() => {
    return () => {
      window.scena?.syncMpvOverlay?.({ active: false }).catch(() => { });
    };
  }, []);

  useEffect(() => {
    if (!isElectronDesktop() || !window.scena?.onMpvOverlayCommand) return;
    return window.scena.onMpvOverlayCommand((cmd) => {
      if (!cmd?.type) return;
      switch (cmd.type) {
        case 'mouseMove':
          bumpHud();
          break;
        case 'hoverChange':
          hudHoveringControlsRef.current = Boolean(cmd.hovering);
          if (cmd.hovering) setHudVisible(true);
          else bumpHud();
          break;
        case 'togglePause':
          handleTogglePlay();
          break;
        case 'reloadLive':
          if (!isWpGuest) snapToLiveEdge(true);
          break;
        case 'toggleMute':
          setMuted(!mutedRef.current);
          bumpHud();
          break;
        case 'setVolume': {
          const vPct = Math.max(0, Math.min(100, Number(cmd.value ?? 100)));
          setVolume(vPct / 100);
          setMuted(vPct <= 0);
          bumpHud();
          break;
        }
        case 'toggleFit': {
          const nextFit = twitchVideoFit === 'fill' ? 'fit' : 'fill';
          scenaClient
            .updateSettings({ twitch_video_fit: nextFit })
            .then(() => queryClient.invalidateQueries({ queryKey: ['settings'] }))
            .catch(() => { });
          bumpHud();
          break;
        }
        case 'setQuality':
          setPreferredTwitchQuality(String(cmd.value || ''));
          bumpHud();
          break;
        case 'toggleChat':
          setShowTwitchChat((prev) => !prev);
          bumpHud();
          break;
        case 'exitFullscreen':
          if (document.fullscreenElement) {
            document.exitFullscreen().catch(() => { });
          } else {
            void setNativeFullscreen(false, false);
          }
          break;
        default:
          break;
      }
    });
  }, [bumpHud, handleTogglePlay, isWpGuest, queryClient, setMuted, setPreferredTwitchQuality, setShowTwitchChat, setVolume, snapToLiveEdge, twitchVideoFit]);

  // Se non siamo su /player e non c'è nessun video attivo in background, non montare nulla
  if (!isPlayerRoute && !target) {
    return null;
  }

  if (isPlayerRoute && !target) {
    return (
      <ErrorCard
        variant="empty"
        title="Nessun contenuto selezionato"
        detail="Scegli un video, una live, una partita, un anime o un film da una delle sorgenti SCENA."
        primaryLabel="Torna alla Home"
        onPrimary={() => navigate('/')}
      />
    );
  }

  if (!target) return null;

  const bookmarkId =
    target.source === 'anime'
      ? `anime:${target.slug || target.mediaId.split(':')[0]}`
      : target.source === 'movies_tv'
        ? `movies_tv:${target.mediaId.split(':')[0]}`
        : target.source === 'twitch' && target.vodId
          ? `twitch:vod:${target.vodId}`
          : `${target.source}:${target.mediaId}`;
  const savedBookmarkIds = new Set((bookmarksData?.items || []).map((b) => b.id));
  const existingBookmark = bookmarksData?.items.find((b) => b.id === bookmarkId);
  const isBookmarked = Boolean(existingBookmark);
  const isTrackingReleases = Boolean(existingBookmark?.track_releases);
  const canTrackReleases = target.source === 'anime' || target.source === 'movies_tv';

  const handleToggleTrackReleases = () => {
    const cleanId = target.mediaId.split(':')[0];
    upsertBookmark.mutate({
      id: bookmarkId,
      source: target.source,
      media_id: target.source === 'anime' ? target.slug || cleanId : cleanId,
      slug: target.slug || (target.source === 'anime' ? cleanId : ''),
      title: scDetailQuery.data?.title?.name || target.title,
      aspect: '2:3',
      cover_url: target.coverUrl || '',
      category:
        target.source === 'anime'
          ? 'anime'
          : target.mediaType === 'tv' || scDetailQuery.data?.title?.type === 'tv'
            ? 'tv'
            : 'saved',
      known_episodes:
        target.source === 'anime'
          ? animeEpisodesQuery.data?.episodes.length || existingBookmark?.known_episodes || 0
          : scDetailQuery.data?.title?.episodes.length || existingBookmark?.known_episodes || 0,
      known_seasons: scDetailQuery.data?.title?.seasons.length || existingBookmark?.known_seasons || 0,
      track_releases: !isTrackingReleases,
      tracked_season: target.seasonNumber || scDetailQuery.data?.title?.current_season || 1,
      watched_episodes: target.episodeNumber ? Math.max(0, target.episodeNumber - 1) : existingBookmark?.watched_episodes,
      current_episode: target.episodeNumber
        ? { season: target.seasonNumber || 1, episode: target.episodeNumber, episode_id: target.episodeId }
        : existingBookmark?.current_episode,
      extra: {
        ...(existingBookmark?.extra || {}),
        type: target.mediaType || scDetailQuery.data?.title?.type,
        seasonNumber: target.seasonNumber || scDetailQuery.data?.title?.current_season,
        episodeId: target.episodeId,
        episodeNumber: target.episodeNumber,
        lang: target.lang,
      },
    });
  };

  const handleToggleBookmark = () => {
    if (isBookmarked) {
      removeBookmark.mutate(bookmarkId);
      return;
    }
    const progressLabel =
      target.source === 'movies_tv' && target.seasonNumber && target.episodeNumber
        ? `S${String(target.seasonNumber).padStart(2, '0')} E${String(target.episodeNumber).padStart(2, '0')}`
        : target.source === 'anime' && target.episodeNumber
          ? `Ep. ${target.episodeNumber}`
          : currentTime > 5
            ? formatDuration(currentTime)
            : '';

    upsertBookmark.mutate({
      id: bookmarkId,
      source: target.source,
      media_id: target.mediaId,
      slug: target.slug || '',
      title: streamQuery.data?.title || target.title,
      aspect: target.source === 'anime' || target.source === 'movies_tv' ? '2:3' : '16:9',
      cover_url: target.coverUrl || '',
      progress_label: progressLabel,
      progress_sec: Math.floor(currentTime),
      duration_sec: Math.floor(duration),
      category:
        target.source === 'anime'
          ? 'anime'
          : target.source === 'movies_tv' && target.mediaType === 'tv'
            ? 'tv'
            : 'saved',
      extra: {
        type: target.mediaType,
        seasonNumber: target.seasonNumber,
        episodeId: target.episodeId,
        episodeNumber: target.episodeNumber,
        lang: target.lang,
        sportType: target.sportType,
        vodId: target.vodId,
        channel: target.source === 'twitch' ? target.mediaId : undefined,
        kind: target.source === 'twitch' && target.vodId ? 'vod' : undefined,
      },
    });
  };

  const handleSeekChange = (val: number) => {
    if (isWpGuest) return;
    if (castSessionRef.current?.active) {
      castMirrorRef.current?.seek(val);
      return;
    }
    const videoEl = videoRef.current;
    if (!videoEl) return;
    videoEl.currentTime = val;
    if (audioRef.current && streamType === 'split') {
      audioRef.current.currentTime = val;
    }
    setCurrentTime(val);
  };

  const handleToggleClipStudio = () => {
    if (target.source !== 'twitch' || !target.mediaId) return;
    setClipStudioOpen((prev) => {
      const next = !prev;
      if (next) {
        setClipError('');
        scenaClient
          .getTwitchClipStatus(target.mediaId)
          .then((st) => setClipBufferSec(st.buffered_sec))
          .catch(() => { });
      }
      return next;
    });
  };

  const handleCreateClip = async (secOverride?: number) => {
    if (target.source !== 'twitch' || !target.mediaId || clipCreating) return;
    const dur = secOverride ?? clipDurationSec;
    setClipCreating(true);
    setClipError('');
    setClipResult(null);
    setClipCopied(false);
    try {
      const res = await scenaClient.createTwitchClip(target.mediaId, '', dur);
      setClipResult(res);
      if (typeof res.buffered_sec === 'number') setClipBufferSec(res.buffered_sec);
    } catch (err) {
      setClipError(err instanceof Error ? err.message : 'Impossibile salvare la clip locale.');
    } finally {
      setClipCreating(false);
    }
  };

  const handleCopyClipUrl = async (url: string) => {
    if (!url) return;
    try {
      if (window.scena?.copyText) await window.scena.copyText(url);
      else await navigator.clipboard.writeText(url);
      setClipCopied(true);
      window.setTimeout(() => setClipCopied(false), 2000);
    } catch { }
  };

  const handleToggleTwitchVods = () => {
    if (isFullscreen && document.fullscreenElement) {
      document.exitFullscreen().catch(() => { });
    }
    setShowTwitchVodsDrawer((prev) => {
      const next = !prev;
      if (next) {
        window.setTimeout(() => {
          vodSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }, 120);
      }
      return next;
    });
  };

  const handleToggleFullscreen = () => {
    hudHoveringControlsRef.current = false;
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => { });
    } else {
      frameRef.current?.requestFullscreen().catch(() => { });
    }
  };

  const handleSendWpChat = (e: FormEvent) => {
    e.preventDefault();
    const txt = wpChatDraft.trim();
    if (!txt) return;
    sendChat.mutate(txt);
    setWpChatDraft('');
  };

  // Azioni YouTube: Mi piace / Non mi piace & Invio commento
  const currentYtRating: YouTubeRating = localYtRating ?? ytEngagementQuery.data?.rating ?? 'none';
  const currentYtLikeText = localYtLikeText ?? ytEngagementQuery.data?.like_count_text ?? '';
  const ytAuthenticated = Boolean(ytEngagementQuery.data?.authenticated);

  const handleRateYouTube = (kind: 'like' | 'dislike') => {
    if (!ytVideoId) return;
    if (!ytAuthenticated) {
      setYtAuthModalReason('Accedi al tuo account YouTube per mettere Mi piace o Non mi piace.');
      setShowYtAuthModal(true);
      return;
    }
    const prevRating = currentYtRating;
    const prevLocalRating = localYtRating;
    const prevLocalLikeText = localYtLikeText;
    const nextRating: YouTubeRating = prevRating === kind ? 'none' : kind;
    const likeDelta = (nextRating === 'like' ? 1 : 0) - (prevRating === 'like' ? 1 : 0);

    setYtRatingErr('');
    setLocalYtRating(nextRating);
    if (likeDelta !== 0) {
      setLocalYtLikeText(adjustLikeCountText(currentYtLikeText, likeDelta));
    }

    rateVideo.mutate(
      { videoId: ytVideoId, rating: nextRating },
      {
        onError: (err) => {
          setLocalYtRating(prevLocalRating);
          setLocalYtLikeText(prevLocalLikeText);
          const msg = err instanceof Error ? err.message : 'Errore valutazione YouTube.';
          setYtRatingErr(msg);
          if (err instanceof ScenaApiException && err.code === 'YOUTUBE_AUTH_REQUIRED') {
            setYtAuthModalReason(msg);
            setShowYtAuthModal(true);
          }
        },
      }
    );
  };

  const handlePostComment = (e: FormEvent) => {
    e.preventDefault();
    if (!ytVideoId) return;
    const text = commentDraft.trim();
    if (!text) return;
    if (!ytAuthenticated) {
      setYtAuthModalReason('Accedi al tuo account YouTube con codice dispositivo per pubblicare un commento.');
      setShowYtAuthModal(true);
      return;
    }
    setCommentNotice('');
    postComment.mutate(
      { videoId: ytVideoId, text },
      {
        onSuccess: (res) => {
          setCommentDraft('');
          setLocalComments((prev) => [res.comment, ...prev]);
          setCommentNotice('Commento pubblicato su YouTube.');
        },
        onError: (err) => {
          const msg = err instanceof Error ? err.message : 'Impossibile inviare il commento.';
          setCommentNotice(msg);
          if (err instanceof ScenaApiException && err.code === 'YOUTUBE_AUTH_REQUIRED') {
            setYtAuthModalReason(msg);
            setShowYtAuthModal(true);
          }
        },
      }
    );
  };



  const handleToggleReplies = async (c: IYouTubeComment, loadMore = false) => {
    if (!ytVideoId) return;
    const isOpen = Boolean(expandedReplies[c.id]);
    if (isOpen && !loadMore) { setExpandedReplies((prev) => ({ ...prev, [c.id]: false })); return; }
    setExpandedReplies((prev) => ({ ...prev, [c.id]: true }));
    const existing = repliesByComment[c.id];
    const nextCont = loadMore ? repliesContinuationByComment[c.id] || '' : c.replies_continuation || '';
    if (!loadMore && existing && existing.length > 0) return;
    setRepliesLoadingByComment((prev) => ({ ...prev, [c.id]: true }));
    setRepliesErrorByComment((prev) => ({ ...prev, [c.id]: '' }));
    try {
      const res = await scenaClient.getYouTubeCommentReplies(ytVideoId, c.id, nextCont);
      setRepliesByComment((prev) => {
        const prevList = loadMore ? prev[c.id] || [] : [];
        const seen = new Set(prevList.map((r) => r.id));
        const merged = [...prevList];
        for (const r of res.replies || []) { if (!seen.has(r.id)) { seen.add(r.id); merged.push(r); } }
        return { ...prev, [c.id]: merged };
      });
      setRepliesContinuationByComment((prev) => ({ ...prev, [c.id]: res.continuation || '' }));
    } catch (err) {
      setRepliesErrorByComment((prev) => ({ ...prev, [c.id]: err instanceof Error ? err.message : 'Impossibile caricare le risposte.' }));
    } finally {
      setRepliesLoadingByComment((prev) => ({ ...prev, [c.id]: false }));
    }
  };

  const handleSubmitReply = async (e: FormEvent, parent: IYouTubeComment) => {
    e.preventDefault();
    if (!ytVideoId) return;
    const text = replyDraft.trim();
    if (!text || replySubmitting) return;
    if (!ytAuthenticated) {
      setYtAuthModalReason('Accedi con Cookie F12 al tuo account YouTube per rispondere ai commenti.');
      setShowYtAuthModal(true);
      return;
    }
    setReplySubmitting(true);
    setReplyInlineErr('');
    setCommentNotice('');
    try {
      const res = await replyToComment.mutateAsync({ videoId: ytVideoId, commentId: parent.id, replyParams: parent.reply_params || '', text });
      setReplyDraft('');
      setReplyOpenFor(null);
      setExpandedReplies((prev) => ({ ...prev, [parent.id]: true }));
      setRepliesByComment((prev) => ({ ...prev, [parent.id]: [res.reply, ...(prev[parent.id] || [])] }));
      setCommentNotice('Risposta pubblicata su YouTube.');
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Impossibile pubblicare la risposta.';
      setReplyInlineErr(msg);
      setCommentNotice(msg);
      if (err instanceof ScenaApiException && (err.code === 'YOUTUBE_AUTH_REQUIRED' || err.code === 'YOUTUBE_COOKIE_REQUIRED_FOR_COMMENTS')) {
        setYtAuthModalReason(msg);
        setShowYtAuthModal(true);
      }
    } finally {
      setReplySubmitting(false);
    }
  };

  const handleLikeComment = async (c: IYouTubeComment) => {
    if (!ytVideoId) return;
    if (!ytAuthenticated) {
      setYtAuthModalReason('Accedi con Cookie F12 al tuo account YouTube per mettere Mi piace ai commenti.');
      setShowYtAuthModal(true);
      return;
    }
    const prevLocal = commentLikeState[c.id];
    const curLiked = prevLocal ? prevLocal.liked : Boolean(c.is_liked);
    const curCount = prevLocal ? prevLocal.countText : c.likes_text || '';
    const nextLiked = !curLiked;
    const nextCount = adjustLikeCountText(curCount, nextLiked ? 1 : -1);
    const actionToken = nextLiked ? c.like_action || '' : c.unlike_action || c.like_action || '';
    setCommentLikeState((prev) => ({ ...prev, [c.id]: { liked: nextLiked, countText: nextCount } }));
    try {
      await likeComment.mutateAsync({ videoId: ytVideoId, commentId: c.id, likeAction: actionToken, liked: nextLiked });
    } catch (err) {
      setCommentLikeState((prev) => ({ ...prev, [c.id]: { liked: curLiked, countText: curCount } }));
      const msg = err instanceof Error ? err.message : 'Impossibile aggiornare il Mi piace al commento.';
      setCommentNotice(msg);
      if (err instanceof ScenaApiException && (err.code === 'YOUTUBE_AUTH_REQUIRED' || err.code === 'YOUTUBE_COOKIE_REQUIRED_FOR_COMMENTS')) {
        setYtAuthModalReason(msg);
        setShowYtAuthModal(true);
      }
    }
  };

  const handleDeleteComment = async (c: IYouTubeComment, parentCommentId = '') => {
    if (!ytVideoId || deletingCommentId) return;
    if (!ytAuthenticated && !c.id.startsWith('local_')) {
      setYtAuthModalReason('Accedi con Cookie F12 al tuo account YouTube per eliminare un commento.');
      setShowYtAuthModal(true);
      return;
    }
    setDeletingCommentId(c.id);
    setCommentNotice('');
    try {
      await deleteComment.mutateAsync({
        videoId: ytVideoId,
        commentId: c.id,
        deleteAction: c.delete_action || '',
        parentCommentId,
      });
      setDeletedCommentIds((prev) => ({ ...prev, [c.id]: true }));
      if (parentCommentId) {
        setRepliesByComment((prev) => ({
          ...prev,
          [parentCommentId]: (prev[parentCommentId] || []).filter((r) => r.id !== c.id),
        }));
      } else {
        setLocalComments((prev) => prev.filter((item) => item.id !== c.id));
      }
      setCommentNotice(parentCommentId ? 'Risposta eliminata.' : 'Commento eliminato.');
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Impossibile eliminare il commento.';
      setCommentNotice(msg);
      if (err instanceof ScenaApiException && (err.code === 'YOUTUBE_AUTH_REQUIRED' || err.code === 'YOUTUBE_COOKIE_REQUIRED_FOR_COMMENTS')) {
        setYtAuthModalReason(msg);
        setShowYtAuthModal(true);
      }
    } finally {
      setDeletingCommentId(null);
    }
  };

  const handleToggleYtDownloadPanel = async () => {
    if (!ytVideoId) return;
    const next = !ytDownloadOpen;
    setYtDownloadOpen(next);
    if (next && !ytDownloadOpts && !ytDownloadLoadingOpts) {
      setYtDownloadLoadingOpts(true);
      setYtDownloadErr('');
      try {
        const res = await scenaClient.getYouTubeDownloadOptions(ytVideoId);
        setYtDownloadOpts(res);
        const preferred = res.video_qualities.find((q) => q.label.startsWith('1080')) || res.video_qualities.find((q) => q.label.startsWith('720')) || res.video_qualities[0];
        if (preferred) setYtDownloadQuality(preferred.label);
      } catch (err) {
        setYtDownloadErr(err instanceof Error ? err.message : 'Impossibile leggere i formati scaricabili.');
      } finally {
        setYtDownloadLoadingOpts(false);
      }
    }
  };

  const handleStartYtDownload = async (askPath = false) => {
    if (!ytVideoId || !window.scena?.youtube?.startDownload) return;
    setYtDownloadErr('');
    const res = await window.scena.youtube.startDownload({ videoId: ytVideoId, title: streamQuery.data?.title || target.title, format: ytDownloadFormat, quality: ytDownloadQuality, askPath });
    if (!res.ok && !res.canceled) setYtDownloadErr(res.message || 'Errore avvio download.');
  };

  const isTwitchLive = target.source === 'twitch' && !target.vodId;
  const isTwitchVod = target.source === 'twitch' && Boolean(target.vodId);

  const handleOpenLatestTwitchVod = async () => {
    if (target.source !== 'twitch') return;
    try {
      const cached = twitchVodsQuery.data?.vods;
      const vods = cached && cached.length > 0 ? cached : (await scenaClient.getTwitchVods(target.mediaId)).vods;
      if (vods && vods.length > 0) {
        const latest = vods[0];
        navigate(
          buildPlayerUrl({
            source: 'twitch',
            mediaId: target.mediaId,
            vodId: latest.id,
            title: latest.title || `${target.mediaId} · VOD`,
            subtitle: `${target.mediaId} · VOD Twitch`,
            coverUrl: latest.thumbnail_url || target.coverUrl,
          })
        );
        return;
      }
    } catch { }
    handleToggleTwitchVods();
  };
  const hidePlayerCursor =
    hideCursorOnIdle &&
    !isMiniMode &&
    !hudVisible &&
    !showTwixySettings &&
    !showCastModal &&
    !clipStudioOpen &&
    !clipResult &&
    !clipError &&
    !diagOpen &&
    !playbackError &&
    !streamQuery.isLoading &&
    resumePromptSec === null;
  const hideFsControls =
    !isMiniMode &&
    isFullscreen &&
    !hudVisible &&
    !showTwixySettings &&
    !showCastModal &&
    !clipStudioOpen &&
    !clipResult &&
    !clipError &&
    !diagOpen &&
    resumePromptSec === null;
  const showVodOnScreenHud =
    !castSession?.active &&
    !isMiniMode &&
    !isWpGuest &&
    !useYouTubeIframe &&
    !streamQuery.data?.isLive &&
    !streamQuery.isLoading &&
    !playbackError &&
    !hideFsControls &&
    (hudVisible || !isPlaying);

  const handleResolveScDomain = async () => {
    setResolvingDomain(true);
    try {
      await scenaClient.resolveScDomain(true);
      await streamQuery.refetch();
    } finally {
      setResolvingDomain(false);
    }
  };

  const miniDisplayTitle =
    target.source === 'twitch' && !target.vodId
      ? target.mediaId
      : streamQuery.data?.title || target.title;

  const isMiniHiddenForSystemPip = isMiniMode && playerExitBehavior === 'system_pip';
  const rootClassName = isMiniMode
    ? isMiniHiddenForSystemPip
      ? styles.miniPlayerHiddenHost
      : styles.miniPlayerShell
    : `${styles.page} ${theaterMode ? styles.pageTheater : ''} ${gamingMode ? styles.pageGaming : ''}`;

  const miniInlineStyle =
    isMiniMode && !isMiniHiddenForSystemPip
      ? miniPlayerPos
        ? { left: miniPlayerPos.x, top: miniPlayerPos.y }
        : { right: 20, bottom: 20 }
      : undefined;

  return (
    <div className={rootClassName} style={miniInlineStyle}>
      {!isMiniMode ? (
        <WatchPartyBar
          state={wpState}
          chatOpen={showWpChat}
          unreadCount={wpUnreadCount}
          onToggleChat={() => setShowWpChat((v) => !v)}
        />
      ) : null}

      {streamQuery.error && !isMiniMode ? (
        apiErr?.code === 'DOMAIN_UNREACHABLE' ? (
          <ErrorCard
            variant="domain_unreachable"
            title="Dominio non raggiungibile"
            detail={apiErr.message}
            urlHint={String(apiErr.details?.domain || '')}
            primaryLabel="Aggiorna dominio da Telegram"
            onPrimary={handleResolveScDomain}
            primaryLoading={resolvingDomain}
            secondaryLabel="Imposta dominio manualmente"
            onSecondary={() => navigate('/settings')}
            secondaryAsLink
          />
        ) : (
          <ErrorCard
            variant="offline"
            title={isTwitchOffline ? 'Canale attualmente offline' : 'Flusso non disponibile'}
            detail={apiErr?.message || (streamQuery.error instanceof Error ? streamQuery.error.message : 'Errore riproduzione.')}
            primaryLabel="Riprova"
            onPrimary={() => streamQuery.refetch()}
            secondaryLabel={isTwitchOffline ? 'Apri VOD' : undefined}
            onSecondary={isTwitchOffline ? () => setShowTwitchVodsFallback(true) : undefined}
          />
        )
      ) : (
        <div
          ref={frameRef}
          className={
            isMiniMode
              ? styles.miniPlayerStage
              : `${styles.stageLayout} ${isFullscreen ? styles.stageLayoutFullscreen : ''} ${hideFsControls ? styles.stageCursorHidden : ''}`
          }
          style={
            !isMiniMode && isFullscreen && isTwitchLive
              ? {
                  display: 'flex',
                  flexDirection: 'row',
                  alignItems: 'stretch',
                  width: '100vw',
                  height: '100vh',
                  maxWidth: 'none',
                  margin: 0,
                  padding: 0,
                  gap: 0,
                  background: '#000',
                }
              : undefined
          }
          onPointerMove={(e) => { if (!isMiniMode && e.pointerType === 'mouse') bumpHud(3000); }}
              onPointerDown={(e) => { if (!isMiniMode && isFullscreen && e.pointerType === 'mouse') bumpHud(3000); }}
        >
          <div
            className={styles.playerColumn}
            style={
              !isMiniMode && isFullscreen && isTwitchLive
                ? {
                    flex: 1,
                    minWidth: 0,
                    height: '100%',
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'stretch',
                    justifyContent: 'center',
                    margin: 0,
                    padding: 0,
                  }
                : undefined
            }
          >
            <div
              ref={playerFrameRef}
              className={`${styles.playerFrame} ${hidePlayerCursor ? styles.playerCursorHidden : ''}`}
              style={
                !isMiniMode && isFullscreen && isTwitchLive
                  ? {
                      flex: 1,
                      width: '100%',
                      height: '100%',
                      maxWidth: 'none',
                      maxHeight: 'none',
                      aspectRatio: 'auto',
                      margin: 0,
                      borderRadius: 0,
                    }
                  : undefined
              }
              onPointerMove={(e) => { if (!isMiniMode && e.pointerType === 'mouse') bumpHud(3000); }}
              onPointerDown={(e) => { if (!isMiniMode && isFullscreen && e.pointerType === 'mouse') bumpHud(3000); }}
              onClick={(e) => { if (!isMiniMode && isFullscreen && e.target === e.currentTarget) handleVideoStageClick(); }}
              onMouseLeave={() => {
                if (!isMiniMode && !isFullscreen) setHudVisible(true);
              }}
            >
              {castSession?.active ? (
                <CastOverlay
                  session={castSession}
                  mirror={castMirror}
                  duration={castDuration}
                  isLive={Boolean(streamQuery.data?.isLive)}
                  compact={isMiniMode}
                  onSessionChange={setCastSession}
                  onChangeDevice={() => setShowCastModal(true)}
                />
              ) : null}
              {castSession?.active && (useTwitchWebview || useYouTubeIframe) ? null : useTwitchWebview ? (
                <webview
                  ref={twitchWebviewRef}
                  key={`tw-wv-${String(target?.mediaId || '').trim().toLowerCase()}`}
                  src={`https://player.twitch.tv/?channel=${encodeURIComponent(String(target?.mediaId || '').trim().toLowerCase())}&parent=player.twitch.tv&muted=false&autoplay=true`}
                  partition="persist:scena-twitch"
                  style={{
                    position: 'absolute',
                    inset: 0,
                    display: 'inline-flex',
                    width: '100%',
                    height: '100%',
                    border: 'none',
                    background: '#000',
                  }}
                />
              ) : useYouTubeIframe ? (
                <>
                  <iframe
                    ref={ytIframeRef}
                    className={styles.video}
                    src={youtubeEmbedSrc}
                    title={streamQuery.data?.title || target.title}
                    allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; fullscreen"
                    allowFullScreen
                    referrerPolicy="strict-origin-when-cross-origin"
                    style={{ border: 'none' }}
                    onLoad={() => {
                      const win = ytIframeRef.current?.contentWindow;
                      if (!win) return;
                      try {
                        win.postMessage(JSON.stringify({ event: 'listening' }), '*');
                        win.postMessage(
                          JSON.stringify({ event: 'command', func: 'addEventListener', args: ['onStateChange'] }),
                          '*'
                        );
                      } catch { }
                    }}
                  />
                  {isWpGuest && !isMiniMode ? (
                    <div
                      style={{ position: 'absolute', inset: 0, zIndex: 10, cursor: 'default' }}
                      onDoubleClick={handleToggleFullscreen}
                      title="Riproduzione controllata dall'host del Watch Party"
                    />
                  ) : null}
                </>
              ) : (
                <>
                  <video
                    key={currentTargetIdentityKey || 'scena-video'}
                    ref={videoRef}
                    className={styles.video}
                    playsInline
                    onClick={isMiniMode ? undefined : handleVideoStageClick}
                    onDoubleClick={isMiniMode ? undefined : handleToggleFullscreen}
                  />
                  <audio ref={audioRef} className={styles.hiddenAudio} />
                </>
              )}

              {/* Overlay Mini-Player trascinabile (visibile fuori da /player su tutti i moduli) */}
              {isMiniMode && !isMiniHiddenForSystemPip ? (
                <div
                  className={`${styles.miniPlayerOverlay} ${!isPlaying || mpvEmbeddedActive || isPip ? styles.miniPlayerOverlayVisible : ''}`}
                  onPointerDown={handleMiniDragStart}
                  title="Trascina per spostare il mini-player"
                >
                  <div className={styles.miniPlayerTopBar}>
                    <div className={styles.miniPlayerTitleGroup}>
                      {streamQuery.data?.isLive ? <span className={styles.miniLiveDot} aria-hidden="true" /> : null}
                      <span className={styles.miniPlayerTitle} title={miniDisplayTitle}>
                        {miniDisplayTitle}
                      </span>
                    </div>
                    <div className={styles.miniPlayerTopBtns}>
                      <button
                        type="button"
                        className={styles.miniCircleBtn}
                        onPointerDown={(e) => e.stopPropagation()}
                        onClick={() => void handleTogglePip()}
                        title={isPip ? 'Esci dal Picture-in-Picture' : 'Apri in Picture-in-Picture'}
                        aria-label={isPip ? 'Esci dal Picture-in-Picture' : 'Apri in Picture-in-Picture'}
                      >
                        <PictureInPicture2 size={13} />
                      </button>
                      <button
                        type="button"
                        className={styles.miniCircleBtn}
                        onPointerDown={(e) => e.stopPropagation()}
                        onClick={() => {
                          if (isPip && mpvEmbeddedActiveRef.current) {
                            scenaClient.setTwitchMpvPip({ enabled: false }).catch(() => { });
                            setIsPip(false);
                          }
                          if (activePlayerUrl) navigate(activePlayerUrl);
                          else navigate(buildPlayerUrl(target));
                        }}
                        title="Torna al player"
                        aria-label="Ingrandisci e torna al player"
                      >
                        <Maximize2 size={13} />
                      </button>
                      <button
                        type="button"
                        className={`${styles.miniCircleBtn} ${styles.miniCloseBtn}`}
                        onClick={handleClosePlayback}
                        title="Chiudi video"
                        aria-label="Chiudi video"
                      >
                        <X size={14} />
                      </button>
                    </div>
                  </div>

                  <button
                    type="button"
                    className={styles.miniCenterPlayBtn}
                    onClick={handleTogglePlay}
                    disabled={isWpGuest}
                    title={isPlaying ? 'Pausa' : 'Riproduci'}
                    aria-label={isPlaying ? 'Pausa' : 'Riproduci'}
                  >
                    {isPlaying ? <Pause size={20} /> : <Play size={20} />}
                  </button>
                </div>
              ) : null}

              {/* Banner video +18 YouTube */}
              {!isMiniMode && target.source === 'youtube' && streamQuery.data?.requiresAuth ? (
                <div
                  style={{
                    position: 'absolute',
                    top: 12,
                    left: '50%',
                    transform: 'translateX(-50%)',
                    zIndex: 25,
                    display: 'flex',
                    alignItems: 'center',
                    gap: 10,
                    padding: '8px 14px',
                    borderRadius: 8,
                    backgroundColor: 'rgba(18, 18, 18, 0.92)',
                    border: '1px solid rgba(255, 255, 255, 0.16)',
                    boxShadow: '0 6px 20px rgba(0,0,0,0.45)',
                    color: '#fff',
                    fontSize: 13,
                  }}
                >
                  <span>Video con limiti di età (+18): accedi con codice YouTube per sbloccarlo.</span>
                  <button
                    type="button"
                    className="sc-btn-primary"
                    style={{ height: 30, fontSize: 12, whiteSpace: 'nowrap' }}
                    onClick={() => {
                      setYtAuthModalReason(
                        'Questo video YouTube ha limiti di età (+18). Inserisci il codice dispositivo per collegare il tuo account e sbloccare la riproduzione diretta.'
                      );
                      setShowYtAuthModal(true);
                    }}
                  >
                    Accedi con codice
                  </button>
                </div>
              ) : null}

              {/* Pannello diagnostico player (Ctrl+Shift+D) */}
              {!isMiniMode && diagOpen ? (
                <div
                  role="region"
                  aria-label="Diagnostica Player"
                  onClick={(e) => e.stopPropagation()}
                  style={{
                    position: 'absolute',
                    top: 12,
                    left: 12,
                    zIndex: 40,
                    maxWidth: 520,
                    background: 'rgba(12, 10, 22, 0.92)',
                    border: '1px solid rgba(168, 85, 247, 0.55)',
                    borderRadius: 10,
                    padding: '12px 14px',
                    color: '#f3f0ff',
                    fontSize: 12,
                    fontFamily: 'monospace',
                    lineHeight: 1.5,
                    boxShadow: '0 8px 28px rgba(124, 58, 237, 0.28)',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
                    <strong>DIAGNOSTICA PLAYER (Ctrl+Shift+D)</strong>
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      style={{ height: 22, padding: '0 6px', fontSize: 11 }}
                      onClick={() => setDiagOpen(false)}
                    >
                      Chiudi
                    </button>
                  </div>
                  <div>
                    Sorgente: {target.source} · Modalità attiva: <strong>{activeModeLabel}</strong>
                  </div>
                  {target.source === 'youtube' ? <div>Fallback YouTube: {fallbackReasonLabel}</div> : null}
                  {target.source === 'movies_tv' ? (
                    <div>Dominio risolto: {streamQuery.data?.resolvedDomain || scDetailQuery.data?.domain || 'auto'}</div>
                  ) : null}
                  <div style={{ wordBreak: 'break-all' }}>URL (senza token): {sanitizedDiagUrl}</div>
                  <div>
                    Stato proxy / HTTP:{' '}
                    {diagHttpStatuses.length > 0
                      ? diagHttpStatuses.join(' | ')
                      : effectiveUrl.includes('/api/v1/proxy/')
                        ? 'Proxy attivo (in attesa richieste)'
                        : 'Diretto'}
                  </div>
                  <div>
                    Errori hls.js / video:{' '}
                    {diagHlsErrors.length > 0 ? diagHlsErrors.join(' ; ') : playbackError || 'Nessuno'}
                  </div>
                </div>
              ) : null}

              {/* Controlli on-screen VOD */}
              {!isMiniMode && !useYouTubeIframe && !streamQuery.data?.isLive && !streamQuery.isLoading && !playbackError ? (
                <div
                  className={`${styles.vodOverlayHud} ${!showVodOnScreenHud ? styles.vodOverlayHudHidden : ''}`}
                  aria-hidden={!showVodOnScreenHud}
                >
                  <button
                    type="button"
                    className={styles.vodHudBtn}
                    onClick={(e) => {
                      e.stopPropagation();
                      handleSeekRelative(-10);
                    }}
                    title="Indietro 10 secondi (←)"
                    aria-label="Indietro 10 secondi"
                  >
                    <RotateCcw size={22} />
                    <span>-10s</span>
                  </button>
                  <button
                    type="button"
                    className={`${styles.vodHudBtn} ${styles.vodHudBtnCenter}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      handleTogglePlay();
                    }}
                    title={isPlaying ? 'Pausa (Spazio)' : 'Riproduci (Spazio)'}
                    aria-label={isPlaying ? 'Pausa' : 'Riproduci'}
                  >
                    {isPlaying ? <Pause size={28} /> : <Play size={28} />}
                  </button>
                  <button
                    type="button"
                    className={styles.vodHudBtn}
                    onClick={(e) => {
                      e.stopPropagation();
                      handleSeekRelative(30);
                    }}
                    title="Avanti 30 secondi (→)"
                    aria-label="Avanti 30 secondi"
                  >
                    <RotateCw size={22} />
                    <span>+30s</span>
                  </button>
                </div>
              ) : null}

              {!isMiniMode && seekFeedback ? <div className={styles.seekFeedbackBadge}>{seekFeedback}</div> : null}

              {/* Clip Studio locale */}
              {!isMiniMode && (clipStudioOpen || clipResult || clipError) ? (
                <div className={styles.clipToast} role="dialog" aria-label="Clip Studio" onClick={(e) => e.stopPropagation()}>
                  <div className={styles.clipToastHeader}>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <Scissors size={14} />
                      {clipResult ? 'Clip salvata sul PC!' : 'Clip Studio (Locale)'}
                    </span>
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      style={{ height: 24, padding: '0 6px' }}
                      onClick={() => {
                        setClipStudioOpen(false);
                        setClipResult(null);
                        setClipError('');
                      }}
                      aria-label="Chiudi Clip Studio"
                    >
                      <X size={12} />
                    </button>
                  </div>

                  {clipStudioOpen && !clipResult ? (
                    <>
                      <p style={{ fontSize: 12, color: 'var(--tertiary-text-color)' }}>
                        Ritaglia gli ultimi secondi dal buffer live in MP4
                        {clipBufferSec !== null ? ` · Buffer pronto: ${Math.round(clipBufferSec)}s` : ''}
                      </p>
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                        {[15, 30, 60, 90, 120].map((sec) => (
                          <button
                            key={sec}
                            type="button"
                            className={clipDurationSec === sec ? 'sc-btn-primary' : 'sc-btn-secondary'}
                            style={{ height: 28, padding: '0 9px', fontSize: 12 }}
                            onClick={() => setClipDurationSec(sec)}
                            disabled={clipCreating}
                          >
                            {sec}s
                          </button>
                        ))}
                      </div>
                      <div className={styles.clipToastActions}>
                        <button
                          type="button"
                          className="sc-btn-primary"
                          style={{ height: 32, fontSize: 12, width: '100%', justifyContent: 'center' }}
                          onClick={() => void handleCreateClip(clipDurationSec)}
                          disabled={clipCreating}
                        >
                          <Scissors size={13} />
                          {clipCreating ? 'Esportazione MP4 in corso…' : `Salva ultimi ${clipDurationSec}s (.mp4)`}
                        </button>
                      </div>
                    </>
                  ) : null}

                  {clipError ? (
                    <p style={{ fontSize: 12, color: 'var(--accent-fg)', lineHeight: 1.4 }}>{clipError}</p>
                  ) : null}

                  {clipResult ? (
                    <>
                      <p style={{ fontSize: 12, color: 'var(--secondary-text-color)', wordBreak: 'break-all' }}>
                        <strong>{clipResult.file_name || clipResult.title}</strong>
                        {clipResult.duration_sec ? ` · ${clipResult.duration_sec}s` : ''}
                        {clipResult.size_bytes ? ` · ${(clipResult.size_bytes / (1024 * 1024)).toFixed(1)} MB` : ''}
                      </p>
                      <p style={{ fontSize: 11, color: 'var(--tertiary-text-color)', wordBreak: 'break-all' }}>
                        {clipResult.file_path || clipResult.clip_url}
                      </p>
                      <div className={styles.clipToastActions}>
                        {clipResult.file_path ? (
                          <>
                            <button
                              type="button"
                              className="sc-btn-primary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => {
                                if (clipResult.file_path && window.scena?.openPath) {
                                  void window.scena.openPath(clipResult.file_path);
                                }
                              }}
                            >
                              <Play size={13} />
                              Apri video
                            </button>
                            <button
                              type="button"
                              className="sc-btn-secondary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => {
                                if (clipResult.file_path && window.scena?.showItemInFolder) {
                                  void window.scena.showItemInFolder(clipResult.file_path);
                                }
                              }}
                            >
                              <FolderOpen size={13} />
                              Cartella
                            </button>
                            <button
                              type="button"
                              className="sc-btn-secondary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => void handleCopyClipUrl(clipResult.file_path || clipResult.clip_url)}
                            >
                              {clipCopied ? <Check size={13} /> : <Copy size={13} />}
                              {clipCopied ? 'Copiato' : 'Percorso'}
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="sc-btn-primary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => void handleCopyClipUrl(clipResult.clip_url)}
                            >
                              {clipCopied ? <Check size={13} /> : <Copy size={13} />}
                              {clipCopied ? 'Link copiato' : 'Copia link'}
                            </button>
                            <button
                              type="button"
                              className="sc-btn-secondary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => {
                                const u = clipResult.edit_url || clipResult.clip_url;
                                if (window.scena?.openExternal) window.scena.openExternal(u);
                                else window.open(u, '_blank', 'noopener,noreferrer');
                              }}
                            >
                              <ExternalLink size={13} />
                              Apri
                            </button>
                          </>
                        )}
                      </div>
                    </>
                  ) : null}
                </div>
              ) : null}

              {!isMiniMode && resumePromptSec !== null ? (
                <div className={styles.resumePromptBar} role="dialog" aria-label="Riprendi riproduzione">
                  <span className={styles.resumePromptText}>
                    Vuoi riprendere da <strong>{formatDuration(resumePromptSec)}</strong>?
                  </span>
                  <div className={styles.resumePromptActions}>
                    <button
                      type="button"
                      className="sc-btn-primary"
                      style={{ height: 30, padding: '0 12px', fontSize: 12 }}
                      onClick={() => {
                        const sec = resumePromptSec;
                        setResumePromptSec(null);
                        resumePromptPendingRef.current = false;
                        if (useYouTubeIframe) {
                          sendYtBridgeCommand({
                            cmd: 'play',
                            sec,
                            paused: false,
                            forceSeek: true,
                          });
                          ytTimeRef.current = sec;
                          ytTimeAtRef.current = Date.now();
                          setCurrentTime(sec);
                        } else if (videoRef.current) {
                          videoRef.current.currentTime = sec;
                          if (audioRef.current && streamType === 'split') {
                            audioRef.current.currentTime = sec;
                          }
                          setCurrentTime(sec);
                          videoRef.current.play().catch(() => { });
                        }
                      }}
                    >
                      Riprendi da {formatDuration(resumePromptSec)}
                    </button>
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      style={{ height: 30, padding: '0 10px', fontSize: 12 }}
                      onClick={() => {
                        setResumePromptSec(null);
                        resumePromptPendingRef.current = false;
                      }}
                    >
                      Dall&apos;inizio
                    </button>
                  </div>
                </div>
              ) : null}

              {!isMiniMode && skipUndoToast ? (
                <div className={styles.skipToastBar} role="status" onClick={(e) => e.stopPropagation()}>
                  <span>{skipUndoToast.label}</span>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    style={{ height: 24, padding: '0 8px', fontSize: 11.5 }}
                    onClick={() => {
                      const backSec = skipUndoToast.fromSec;
                      setSkipUndoToast(null);
                      seekPlayerTo(backSec);
                    }}
                  >
                    Annulla
                  </button>
                </div>
              ) : null}

              {!isMiniMode && !isWpGuest && activeSkipSegment && (
                (target.source === 'youtube' && (
                  (['intro', 'recap', 'preview'].includes(activeSkipSegment.category) && !introSkipEnabled) ||
                  (['sponsor', 'selfpromo', 'interaction', 'music_offtopic'].includes(activeSkipSegment.category) && !sponsorSkipEnabled)
                )) ||
                ((target.source === 'anime' || target.source === 'movies_tv') && !introSkipEnabled) ||
                (activeSkipSegment.category === 'outro' && !(target.source === 'anime' && introSkipEnabled && activeSkipSegment.verified))
              ) ? (
                <button
                  type="button"
                  className={styles.skipOverlayBtn}
                  onClick={(e) => {
                    e.stopPropagation();
                    skippedSegIdsRef.current.add(activeSkipSegment.id);
                    seekPlayerTo(activeSkipSegment.end);
                  }}
                >
                  <FastForward size={14} />
                  <span>Salta {activeSkipSegment.label}</span>
                </button>
              ) : !isMiniMode && !isWpGuest && !activeSkipSegment && manualFallbackIntroSec > 0 ? (
                <div className={styles.skipFallbackWrap} onClick={(e) => e.stopPropagation()}>
                  <button
                    type="button"
                    className={styles.skipOverlayBtn}
                    onClick={() => {
                      setManualIntroDismissed(true);
                      const fromSec = currentTime;
                      seekPlayerTo(currentTime + manualFallbackIntroSec);
                      setSkipUndoToast({
                        label: `Intro saltata (+${manualFallbackIntroSec === 90 ? '1:30' : '1:00'})`,
                        fromSec,
                      });
                      if (skipUndoTimerRef.current !== null) window.clearTimeout(skipUndoTimerRef.current);
                      skipUndoTimerRef.current = window.setTimeout(() => setSkipUndoToast(null), 5200);
                    }}
                    title="Salta l'opening di durata standard (+1:30 anime / +1:00 serie TV)"
                  >
                    <FastForward size={14} />
                    <span>Salta Intro (+{manualFallbackIntroSec === 90 ? '1:30' : '1:00'})</span>
                  </button>
                  <button
                    type="button"
                    className={styles.skipDismissBtn}
                    onClick={() => setManualIntroDismissed(true)}
                    aria-label="Nascondi Salta Intro"
                    title="Nascondi"
                  >
                    <X size={12} />
                  </button>
                </div>
              ) : null}

              {!isMiniMode && autoNextCountdown !== null && nextEpisodeTarget ? (
                <div className={styles.autoNextCard} role="dialog" aria-label="Prossimo episodio">
                  <div className={styles.autoNextTitle}>Prossimo episodio tra <strong>{autoNextCountdown}s</strong></div>
                  <div className={styles.autoNextSubtitle} title={nextEpisodeTarget.label}>{nextEpisodeTarget.label}</div>
                  <div className={styles.autoNextActions}>
                    <button type="button" className="sc-btn-primary" style={{ height: 30, padding: '0 12px', fontSize: 12 }} onClick={() => { const dest = nextEpisodeTarget.url; setAutoNextCountdown(null); navigate(dest); }}>
                      <SkipForward size={13} />Guarda ora
                    </button>
                    <button type="button" className="sc-btn-secondary" style={{ height: 30, padding: '0 10px', fontSize: 12 }} onClick={() => setAutoNextCountdown(null)}>Annulla</button>
                  </div>
                </div>
              ) : null}

              {streamQuery.isLoading ? (
                <div className={styles.loadingOverlay}>Estrazione flusso video in corso…</div>
              ) : playbackError && !useYouTubeIframe && !isMiniMode ? (
                <div className={styles.loadingOverlay}>
                  <p>{playbackError}</p>
                  <button type="button" className="sc-btn-primary" onClick={() => streamQuery.refetch()}>
                    Riprova
                  </button>
                </div>
              ) : null}
            </div>

            {!isMiniMode && isTwitchLive ? (
              <div
                ref={twixyDeckRef}
                className={`${styles.twixyDeck} ${hideFsControls || useNativeMpvFsOverlay ? styles.controlsBarHidden : ''}`}
                onPointerDown={() => {
                  if (isFullscreen) bumpHud(3000);
                }}
                onMouseEnter={() => {
                  hudHoveringControlsRef.current = true;
                  setHudVisible(true);
                }}
                onMouseLeave={() => {
                  hudHoveringControlsRef.current = false;
                  bumpHud();
                }}
              >
                {/* RIGA 1: LIVE · Pausa · Apri VOD · Timeline · Tempo · Volume */}
                <div className={styles.twixyRow1}>
                  <button
                    type="button"
                    className={styles.twixyLivePill}
                    onClick={() => {
                      if (!isWpGuest) snapToLiveEdge(true);
                    }}
                    disabled={isWpGuest}
                    title={
                      isWpGuest
                        ? 'Diretta sincronizzata con l’host del Watch Party'
                        : 'In diretta — clicca per riagganciare il live edge'
                    }
                  >
                    LIVE
                  </button>

                  {!isWpGuest ? (
                    <>
                      <button
                        type="button"
                        className={styles.twixyIconBtn}
                        onClick={handleTogglePlay}
                        title={isPlaying ? 'Pausa (Spazio)' : 'Riprendi (Spazio)'}
                        aria-label={isPlaying ? 'Pausa' : 'Riprendi'}
                      >
                        {isPlaying ? <Pause size={14} /> : <Play size={14} />}
                      </button>

                      <button
                        type="button"
                        className={styles.twixyTextBtn}
                        onClick={() => void handleOpenLatestTwitchVod()}
                        title="Apri il VOD di questa live dall'inizio"
                      >
                        Apri VOD
                      </button>
                    </>
                  ) : (
                    <span className={styles.twixyGuestTag}>Host Sync</span>
                  )}

                  <div className={styles.twixySeekWrap}>
                    <input
                      type="range"
                      className={styles.twixySeekRange}
                      min={0}
                      max={duration > 0 ? duration : 100}
                      step={1}
                      value={duration > 0 ? Math.min(currentTime, duration) : 100}
                      disabled={isWpGuest || duration <= 0}
                      onChange={(e) => {
                        if (!isWpGuest && duration > 0) handleSeekChange(Number(e.target.value));
                      }}
                      aria-label="Timeline diretta"
                    />
                  </div>

                  {mpvNotice ? (
                    <button
                      type="button"
                      className={styles.twixyGuestTag}
                      onClick={() => void snapToLiveEdge(true)}
                      title="MPV Hardware integrato attivo — clicca per riagganciare il live edge"
                    >
                      {mpvNotice}
                    </button>
                  ) : null}

                  <span className={styles.twixyTimeText} title="Durata live">
                    {formattedTwitchUptime}
                  </span>

                  <div className={styles.twixyVolWrap}>
                    <button
                      type="button"
                      className={styles.twixyVolBtn}
                      onClick={() => setMuted(!muted)}
                      title={muted ? 'Riattiva audio (M)' : 'Disattiva audio (M)'}
                      aria-label={muted ? 'Riattiva audio' : 'Disattiva audio'}
                    >
                      {muted || volume === 0 ? <VolumeX size={14} /> : <Volume2 size={14} />}
                      <span className={styles.twixyVolPct}>{Math.round((muted ? 0 : volume) * 100)}%</span>
                    </button>
                    <input
                      type="range"
                      className={styles.twixyVolRange}
                      min={0}
                      max={1}
                      step={0.05}
                      value={muted ? 0 : volume}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        setVolume(v);
                        if (v > 0 && muted) setMuted(false);
                      }}
                      aria-label="Volume"
                    />
                  </div>
                </div>

                {/* RIGA 2: Chat · Teatro · Cast · PiP · Clip · Watch Party  |  Condividi · Preferito/Bookmark · Gaming · Qualità · Impostazioni · Fullscreen · Chiudi */}
                <div className={styles.twixyRow2}>
                  <div className={styles.twixyGroupLeft}>
                    <button
                      type="button"
                      className={`${styles.twixyIconBtn} ${showTwitchChat ? styles.twixyBtnActive : ''}`}
                      onClick={() => setShowTwitchChat((v) => !v)}
                      title="Mostra / Nascondi Chat"
                      aria-label="Mostra o nascondi chat"
                    >
                      <MessageSquare size={15} />
                    </button>

                    <button
                      type="button"
                      className={`${styles.twixyIconBtn} ${theaterMode ? styles.twixyBtnActive : ''}`}
                      onClick={toggleSidebar}
                      title={theaterMode ? 'Esci da Modalità Teatro (mostra barra laterale)' : 'Modalità Teatro (nascondi barra laterale)'}
                      aria-label={theaterMode ? 'Esci da Modalità Teatro' : 'Modalità Teatro'}
                    >
                      <RectangleHorizontal size={15} />
                    </button>

                    <button
                      type="button"
                      className={`${styles.twixyIconBtn} ${castSession?.active ? styles.twixyBtnActive : ''}`}
                      onClick={() => setShowCastModal(true)}
                      disabled={!effectiveUrl}
                      title={castSession?.active ? `In trasmissione su ${castSession.device_name}` : 'Trasmetti su TV / Chromecast / Firestick'}
                      aria-label="Trasmetti su TV"
                    >
                      <Cast size={15} />
                    </button>

                    <button
                      type="button"
                      className={`${styles.twixyIconBtn} ${isPip ? styles.twixyBtnActive : ''}`}
                      onClick={() => void handleTogglePip(false)}
                      title="Picture-in-Picture (PiP)"
                      aria-label="Picture-in-Picture"
                    >
                      <PictureInPicture2 size={15} />
                    </button>

                    {!isWpGuest ? (
                      <button
                        type="button"
                        className={`${styles.twixyTextBtn} ${clipStudioOpen ? styles.twixyBtnActive : ''}`}
                        onClick={handleToggleClipStudio}
                        disabled={clipCreating}
                        title="Crea Clip (ultimi 15s-120s in MP4)"
                      >
                        <Scissors size={14} />
                        <span>{clipCreating ? 'Esporto…' : 'Clip'}</span>
                      </button>
                    ) : null}
                  </div>

                  <div className={styles.twixyGroupRight}>
                    {originalContentShareUrl ? (
                      <button
                        type="button"
                        className={`${styles.twixyIconBtn} ${shareCopied ? styles.twixyBtnActive : ''}`}
                        onClick={() => void handleShareOriginalLink()}
                        title={shareCopied ? 'Link copiato!' : 'Condividi Live'}
                        aria-label="Condividi Live"
                      >
                        {shareCopied ? <Check size={15} /> : <Share2 size={15} />}
                      </button>
                    ) : null}

                    <button
                      type="button"
                      className={`${styles.twixyIconBtn} ${isBookmarked ? styles.twixyBtnActive : ''}`}
                      onClick={handleToggleBookmark}
                      title={isBookmarked ? 'Rimuovi dai Bookmark' : 'Salva nei Bookmark'}
                      aria-label={isBookmarked ? 'Rimuovi dai Bookmark' : 'Salva nei Bookmark'}
                    >
                      <Bookmark size={15} fill={isBookmarked ? 'currentColor' : 'none'} />
                    </button>

                    <button
                      type="button"
                      className={`${styles.twixyTextBtn} ${gamingMode ? styles.twixyBtnAccent : ''}`}
                      onClick={() => setGamingMode((v) => !v)}
                      title={gamingMode ? 'Modalità Gaming attiva (riduce animazioni e carico UI)' : 'Attiva Modalità Gaming'}
                    >
                      <Gamepad2 size={15} />
                      <span>Gaming</span>
                    </button>

                    {(streamQuery.data?.explicitQualities.length || 0) > 0 ? (
                      <select
                        className={styles.twixyQualitySelect}
                        aria-label="Qualità stream"
                        title="Qualità stream"
                        value={streamQuery.data?.activeQualityValue || ''}
                        onChange={(e) => setPreferredTwitchQuality(e.target.value)}
                      >
                        {streamQuery.data?.explicitQualities.map((q) => (
                          <option key={q.label} value={q.value}>
                            {q.label}
                          </option>
                        ))}
                      </select>
                    ) : null}

                    <button
                      type="button"
                      className={styles.twixyIconBtn}
                      onClick={handleToggleFullscreen}
                      title={isFullscreen ? 'Esci da schermo intero (F)' : 'Schermo Intero (F)'}
                      aria-label={isFullscreen ? 'Esci da schermo intero' : 'Schermo intero'}
                    >
                      {isFullscreen ? <Minimize size={15} /> : <Maximize size={15} />}
                    </button>

                    {!isWpGuest ? (
                      <button
                        type="button"
                        className={styles.twixyCloseBtn}
                        onClick={handleClosePlayback}
                        title="Chiudi player"
                        aria-label="Chiudi player"
                      >
                        <X size={14} />
                      </button>
                    ) : null}
                  </div>
                </div>
              </div>
            ) : !isMiniMode ? (
              <div
                className={`${styles.controlsBar} ${hideFsControls ? styles.controlsBarHidden : ''}`}
                onPointerDown={() => {
                  if (isFullscreen) bumpHud(3000);
                }}
                onMouseEnter={() => {
                  hudHoveringControlsRef.current = true;
                  setHudVisible(true);
                }}
                onMouseLeave={() => {
                  hudHoveringControlsRef.current = false;
                  bumpHud();
                }}
              >
                {!useYouTubeIframe && !useTwitchWebview ? (
                  <div className={styles.seekRow}>
                    {streamQuery.data?.isLive ? (
                      <button
                        type="button"
                        className={`${styles.livePillBtn} ${liveLatencySec !== null && liveLatencySec > 4.5 ? styles.livePillBtnBehind : ''}`}
                        onClick={() => {
                          if (!isWpGuest) snapToLiveEdge(true);
                        }}
                        disabled={isWpGuest}
                        title={
                          isWpGuest
                            ? 'Diretta sincronizzata con l’host del Watch Party'
                            : 'Clicca per riagganciare istantaneamente la diretta'
                        }
                      >
                        <span>● LIVE</span>
                        {liveLatencySec !== null ? <span>· {liveLatencySec.toFixed(1)}s</span> : null}
                      </button>
                    ) : (
                      <>
                        <span className={styles.timeText}>{formatDuration(currentTime)}</span>
                        <div className={styles.seekTrackWrap}>
                          {duration > 0 && skipSegments.length > 0 ? (
                            <div className={styles.seekSegmentsOverlay} aria-hidden="true">
                              {skipSegments.map((seg) => {
                                const leftPct = Math.max(0, Math.min(100, (seg.start / duration) * 100));
                                const widthPct = Math.max(0.6, Math.min(100 - leftPct, ((seg.end - seg.start) / duration) * 100));
                                return (
                                  <span
                                    key={seg.id}
                                    className={styles.seekSegmentMark}
                                    style={{ left: `${leftPct}%`, width: `${widthPct}%`, backgroundColor: seg.color }}
                                    title={`${seg.label} (${formatDuration(seg.start)}–${formatDuration(seg.end)})`}
                                  />
                                );
                              })}
                            </div>
                          ) : null}
                          <input
                            type="range"
                            className={styles.seekRange}
                            min={0}
                            max={duration > 0 ? duration : 100}
                            step={1}
                            value={Math.min(currentTime, duration || 100)}
                            disabled={isWpGuest}
                            tabIndex={isWpGuest ? -1 : 0}
                            style={isWpGuest ? { pointerEvents: 'none', opacity: 0.7 } : undefined}
                            onChange={(e) => {
                              if (!isWpGuest) handleSeekChange(Number(e.target.value));
                            }}
                            aria-label={
                              isWpGuest ? 'Avanzamento riproduzione (controllato dall’host)' : 'Avanzamento riproduzione'
                            }
                          />
                        </div>
                        <span className={styles.timeText}>{formatDuration(duration)}</span>
                      </>
                    )}
                  </div>
                ) : null}

                <div className={styles.controlsRow}>
                  <div className={styles.controlsLeft}>
                    {isWpGuest ? (
                      <span
                        style={{
                          fontSize: 12,
                          fontWeight: 600,
                          color: 'var(--accent-fg)',
                          padding: '4px 10px',
                          borderRadius: 6,
                          backgroundColor: 'var(--search-bar-color)',
                          border: '1px solid var(--border-subtle-color)',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        Sincronizzato con l’host
                      </span>
                    ) : (
                      <>
                        <button
                          type="button"
                          className={styles.ctrlBtn}
                          onClick={() => handleSeekRelative(-10)}
                          title="Indietro 10s (←)"
                          aria-label="Indietro 10 secondi"
                        >
                          <RotateCcw size={14} />
                          -10s
                        </button>

                        <button
                          type="button"
                          className={styles.ctrlBtn}
                          onClick={handleTogglePlay}
                          aria-label={isPlaying ? 'Pausa' : 'Riproduci'}
                          title={
                            streamQuery.data?.isLive && !isPlaying
                              ? 'Riprendi dalla diretta'
                              : isPlaying
                                ? 'Pausa (Spazio)'
                                : 'Riproduci (Spazio)'
                          }
                        >
                          {isPlaying ? <Pause size={15} /> : <Play size={15} />}
                          {isPlaying ? 'Pausa' : streamQuery.data?.isLive ? 'Diretta' : 'Play'}
                        </button>

                        <button
                          type="button"
                          className={styles.ctrlBtn}
                          onClick={() => handleSeekRelative(streamQuery.data?.isLive ? 10 : 30)}
                          title={streamQuery.data?.isLive ? 'Avanti 10s (→)' : 'Avanti 30s (→)'}
                          aria-label={streamQuery.data?.isLive ? 'Avanti 10 secondi' : 'Avanti 30 secondi'}
                        >
                          {streamQuery.data?.isLive ? '+10s' : '+30s'}
                          <RotateCw size={14} />
                        </button>
                      </>
                    )}

                    {!useYouTubeIframe || isWpGuest ? (
                      <>
                        <button
                          type="button"
                          className={styles.ctrlBtn}
                          onClick={() => setMuted(!muted)}
                          aria-label={muted ? 'Riattiva audio' : 'Disattiva audio'}
                          title={muted ? 'Riattiva audio (M)' : 'Disattiva audio (M)'}
                        >
                          {muted || volume === 0 ? <VolumeX size={15} /> : <Volume2 size={15} />}
                        </button>

                        <input
                          type="range"
                          className={styles.volumeRange}
                          min={0}
                          max={1}
                          step={0.05}
                          value={muted ? 0 : volume}
                          onChange={(e) => {
                            const v = Number(e.target.value);
                            setVolume(v);
                            if (v > 0 && muted) setMuted(false);
                          }}
                          aria-label="Volume"
                        />
                      </>
                    ) : null}
                  </div>

                  <div className={styles.controlsRight}>
                    {!useYouTubeIframe && hlsLevels.length > 1 ? (
                      <select
                        className={styles.select}
                        aria-label="Qualità video"
                        value={activeHlsLevel}
                        onChange={(e) => {
                          const lvl = Number(e.target.value);
                          setActiveHlsLevel(lvl);
                          if (hlsRef.current) hlsRef.current.currentLevel = lvl;
                        }}
                      >
                        <option value={-1}>Qualità: Auto</option>
                        {hlsLevels.map((l) => (
                          <option key={l.index} value={l.index}>
                            {l.label}
                          </option>
                        ))}
                      </select>
                    ) : null}

                    {!useYouTubeIframe && hlsLevels.length <= 1 && (streamQuery.data?.explicitQualities.length || 0) > 1 ? (
                      <select
                        className={styles.select}
                        aria-label="Qualità o feed"
                        value={
                          target.source === 'youtube'
                            ? youtubeOverrideUrl || streamQuery.data?.activeQualityValue || ''
                            : streamQuery.data?.activeQualityValue || ''
                        }
                        onChange={(e) => {
                          const val = e.target.value;
                          if (target.source === 'twitch') {
                            setPreferredTwitchQuality(val);
                          } else if (target.source === 'sport') {
                            setSelectedSportStreamIndex(Number(val) || 0);
                          } else if (target.source === 'youtube') {
                            setYoutubeOverrideUrl(val);
                          }
                        }}
                      >
                        {streamQuery.data?.explicitQualities.map((q) => (
                          <option key={q.label} value={q.value}>
                            {q.label}
                          </option>
                        ))}
                      </select>
                    ) : null}

                    {!useYouTubeIframe && audioTracks.length > 1 ? (
                      <select
                        className={styles.select}
                        aria-label="Traccia audio"
                        value={activeAudioTrack}
                        onChange={(e) => {
                          const idx = Number(e.target.value);
                          setActiveAudioTrack(idx);
                          if (hlsRef.current) hlsRef.current.audioTrack = idx;
                        }}
                      >
                        {audioTracks.map((tr) => (
                          <option key={tr.index} value={tr.index}>
                            Audio: {tr.label}
                          </option>
                        ))}
                      </select>
                    ) : null}

                    {!useYouTubeIframe && subtitleTracks.length > 0 ? (
                      <select
                        className={styles.select}
                        aria-label="Sottotitoli"
                        value={activeSubtitleTrack}
                        onChange={(e) => {
                          const idx = Number(e.target.value);
                          setActiveSubtitleTrack(idx);
                          if (hlsRef.current) hlsRef.current.subtitleTrack = idx;
                        }}
                      >
                        <option value={-1}>Sottotitoli: Off</option>
                        {subtitleTracks.map((tr) => (
                          <option key={tr.index} value={tr.index}>
                            Sub: {tr.label}
                          </option>
                        ))}
                      </select>
                    ) : null}

                    <div className={styles.controlsActionsGroup}>

                    {originalContentShareUrl ? (
                      <button
                        type="button"
                        className={`${styles.ctrlBtn} ${shareCopied ? styles.ctrlBtnActive : ''}`}
                        onClick={() => void handleShareOriginalLink()}
                        title={`Condividi link originale (${originalContentShareUrl})`}
                        aria-label="Condividi link originale"
                      >
                        {shareCopied ? <Check size={14} /> : <Share2 size={14} />}
                        {shareCopied ? 'Link copiato' : 'Condividi'}
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className={`${styles.ctrlBtn} ${isBookmarked ? styles.ctrlBtnActive : ''}`}
                      onClick={handleToggleBookmark}
                    >
                      <Bookmark size={14} fill={isBookmarked ? 'currentColor' : 'none'} />
                      {isTwitchVod
                        ? isBookmarked
                          ? 'VOD salvato'
                          : 'Salva VOD'
                        : isBookmarked
                          ? 'Salvato'
                          : 'Salva'}
                    </button>

                    <button
                      type="button"
                      className={`${styles.ctrlBtn} ${castSession?.active ? styles.ctrlBtnActive : ''}`}
                      onClick={() => setShowCastModal(true)}
                      disabled={!effectiveUrl && !youtubeEmbedSrc}
                      title={
                        castSession?.active
                          ? `In trasmissione su ${castSession.device_name}`
                          : 'Trasmetti su Chromecast, Smart TV, Firestick, Kodi o rete locale'
                      }
                    >
                      <Cast size={14} />
                      {castSession?.active ? 'In trasmissione' : 'Trasmetti'}
                    </button>

                    {target.source === 'twitch' && !isWpGuest ? (
                      <>
                        {isTwitchLive ? (
                          <button
                            type="button"
                            className={`${styles.ctrlBtn} ${clipStudioOpen ? styles.ctrlBtnActive : ''}`}
                            onClick={handleToggleClipStudio}
                            disabled={clipCreating}
                            title="Clip Studio locale (salva ultimi 15s-120s in MP4)"
                          >
                            <Scissors size={14} />
                            {clipCreating ? 'Esporto…' : 'Clip'}
                          </button>
                        ) : null}
                        {isTwitchVod ? (
                          <button
                            type="button"
                            className={styles.ctrlBtn}
                            onClick={() =>
                              navigate(
                                buildPlayerUrl({
                                  source: 'twitch',
                                  mediaId: target.mediaId,
                                  title: target.mediaId,
                                  coverUrl: target.coverUrl,
                                })
                              )
                            }
                            title="Torna alla diretta del canale"
                          >
                            <Radio size={14} />
                            Live
                          </button>
                        ) : null}
                        <button
                          type="button"
                          className={`${styles.ctrlBtn} ${showTwitchVodsDrawer ? styles.ctrlBtnActive : ''}`}
                          onClick={handleToggleTwitchVods}
                          title="Sfoglia i VOD di questo canale"
                        >
                          <Film size={14} />
                          VOD
                        </button>
                        {isTwitchLive ? (
                          <button
                            type="button"
                            className={`${styles.ctrlBtn} ${showTwitchChat ? styles.ctrlBtnActive : ''}`}
                            onClick={() => setShowTwitchChat((v) => !v)}
                            title="Mostra/nascondi chat live Twitch"
                          >
                            <MessageSquare size={14} />
                            Chat
                          </button>
                        ) : null}
                      </>
                    ) : null}

                    </div>

                    <div className={styles.controlsPlaybackOptionsGroup}>
                      <span className={styles.mobilePlaybackLabel}>Riproduzione:</span>
                      {isMultiEpisodeContent && !isWpGuest ? (
                      <button
                        type="button"
                        className={`${styles.ctrlBtn} ${autoNextEnabled ? styles.ctrlBtnActive : ''}`}
                        onClick={handleToggleAutoNext}
                        title={autoNextEnabled ? 'Auto-Next attivo: passa automaticamente al prossimo episodio' : 'Auto-Next disattivato'}
                        aria-pressed={autoNextEnabled}
                      >
                        <SkipForward size={14} />Auto-Next
                      </button>
                    ) : null}

                    {isIntroSkipSource && !isWpGuest ? (
                      <button
                        type="button"
                        className={`${styles.ctrlBtn} ${introSkipEnabled ? styles.ctrlBtnActive : ''}`}
                        onClick={handleToggleIntroSkip}
                        title={
                          introSkipEnabled
                            ? target.source === 'youtube'
                              ? `Intro Skip attivo${hasVerifiedIntroSeg ? ' (intro rilevate da SponsorBlock)' : ' (salta automaticamente le intro rilevate da SponsorBlock)'}`
                              : `Intro Skip attivo${hasVerifiedIntroSeg ? ' (timestamp rilevati dal DB)' : ' (ricerca intelligente + tasto rapido)'}`
                            : 'Intro Skip disattivato'
                        }
                        aria-pressed={introSkipEnabled}
                      >
                        <FastForward size={14} />Intro Skip
                      </button>
                    ) : null}

                    {isSponsorSkipSource && !isWpGuest ? (
                      <button
                        type="button"
                        className={`${styles.ctrlBtn} ${sponsorSkipEnabled ? styles.ctrlBtnActive : ''}`}
                        onClick={handleToggleSponsorSkip}
                        title={
                          sponsorSkipEnabled
                            ? `Sponsor Skip attivo (${skipSegments.length} segmenti rilevati su questo video)`
                            : 'Sponsor Skip disattivato'
                        }
                        aria-pressed={sponsorSkipEnabled}
                      >
                        <ShieldCheck size={14} />Sponsor Skip
                      </button>
                    ) : null}

                    <button
                      type="button"
                      className={`${styles.ctrlBtn} ${isPip ? styles.ctrlBtnActive : ''}`}
                      onClick={() => void handleTogglePip(false)}
                      title="Picture-in-Picture di sistema (tasto P)"
                      aria-label="Picture-in-Picture"
                    >
                      <PictureInPicture2 size={15} />
                      PiP
                    </button>

                    <button
                      type="button"
                      className={styles.ctrlBtn}
                      onClick={handleToggleFullscreen}
                      aria-label={isFullscreen ? 'Esci da schermo intero' : 'Schermo intero'}
                      title={isFullscreen ? 'Esci da schermo intero (F)' : 'Schermo intero (F)'}
                    >
                      {isFullscreen ? <Minimize size={15} /> : <Maximize size={15} />}
                    </button>

                                        </div>

                    <div className={styles.controlsCloseGroup}>
                      {!isWpGuest ? (
                      <>
                        <span className={styles.controlsDivider} aria-hidden="true" />

                        <button
                          type="button"
                          className={styles.closePlayerBtn}
                          onClick={handleClosePlayback}
                          title="Ferma e chiudi il player (senza mini-player)"
                          aria-label="Chiudi video"
                        >
                          <X size={14} />
                          <span>Chiudi</span>
                        </button>
                      </>
                    ) : null}
                    </div>
                  </div>
                </div>
              </div>
            ) : null}

            {!isMiniMode && !isFullscreen && isTwitchLive ? (
              <section className={styles.twixyInfoBar} aria-label="Informazioni streamer">
                <div className={styles.twixyInfoLeft}>
                  <div className={styles.twixyAvatarRing}>
                    {streamQuery.data?.twitchAvatarUrl || target.coverUrl ? (
                      <img
                        className={styles.twixyAvatarImg}
                        src={streamQuery.data?.twitchAvatarUrl || target.coverUrl}
                        alt={streamQuery.data?.twitchDisplayName || target.mediaId}
                      />
                    ) : (
                      <div className={styles.twixyAvatarFallback}>
                        {(streamQuery.data?.twitchDisplayName || target.mediaId).slice(0, 2).toUpperCase()}
                      </div>
                    )}
                  </div>

                  <div className={styles.twixyInfoMeta}>
                    <div className={styles.twixyNameRow}>
                      <span className={styles.twixyDisplayName}>
                        {streamQuery.data?.twitchDisplayName || target.mediaId}
                      </span>
                      {streamQuery.data?.twitchIsVerified ? (
                        <BadgeCheck size={15} className={styles.twixyVerifiedIcon} aria-label="Verificato" />
                      ) : null}
                    </div>

                    <div
                      className={styles.twixySubRow}
                      title={streamQuery.data?.title || target.title}
                    >
                      {streamQuery.data?.twitchGame ? (
                        <>
                          <span className={styles.twixyCategory}>{streamQuery.data.twitchGame}</span>
                          <span className={styles.twixySubDot}>·</span>
                        </>
                      ) : null}
                      <span className={styles.twixyStreamTitle}>
                        {streamQuery.data?.title || target.title}
                      </span>
                    </div>

                    {(streamQuery.data?.twitchTags?.length || 0) > 0 ? (
                      <div className={styles.twixyTagsRow}>
                        {streamQuery.data?.twitchTags?.map((tag) => (
                          <span key={tag} className={styles.twixyTagPill}>
                            {tag}
                          </span>
                        ))}
                      </div>
                    ) : null}
                  </div>
                </div>

                <div className={styles.twixyInfoActions}>
                  <button
                    type="button"
                    className={`${styles.twixyInfoBtn} ${showTwitchVodsDrawer ? styles.twixyInfoBtnActive : ''}`}
                    onClick={handleToggleTwitchVods}
                    title="Sfoglia l'archivio VOD di questo canale"
                  >
                    Archivio VOD
                  </button>

                  <button
                    type="button"
                    className={`${styles.twixyInfoBtn} ${isTwitchFav ? styles.twixyInfoBtnFav : ''}`}
                    onClick={() => toggleTwitchFavorite.mutate(target.mediaId)}
                    title={isTwitchFav ? 'Rimuovi dai Preferiti' : 'Aggiungi ai Preferiti'}
                  >
                    <Star size={13} fill={isTwitchFav ? 'currentColor' : 'none'} />
                    <span>{isTwitchFav ? 'Preferito' : 'Preferiti'}</span>
                  </button>

                  <button
                    type="button"
                    className={`${styles.twixyInfoBtn} ${isTwitchFollowed ? styles.twixyInfoBtnFollowed : styles.twixyInfoBtnFollow}`}
                    onClick={() => {
                      const url = `https://www.twitch.tv/${encodeURIComponent(target.mediaId)}`;
                      if (window.scena?.openExternal) window.scena.openExternal(url);
                      else window.open(url, '_blank', 'noopener,noreferrer');
                    }}
                    title={isTwitchFollowed ? 'Segui già questo canale su Twitch' : 'Segui questo canale su Twitch'}
                  >
                    {isTwitchFollowed ? (
                      <>
                        <span>Seguito</span>
                        <Check size={13} />
                      </>
                    ) : (
                      <span>Segui</span>
                    )}
                  </button>

                  <button
                    type="button"
                    className={`${styles.twixyInfoBtn} ${shareCopied ? styles.twixyInfoBtnActive : ''}`}
                    onClick={() => void handleShareOriginalLink()}
                    title="Copia link del canale Twitch"
                  >
                    {shareCopied ? 'Copiato ✓' : 'Condividi'}
                  </button>
                </div>
              </section>
            ) : null}
          </div>

          {!isMiniMode && isTwitchLive && showTwitchChat ? (
            <aside className={styles.twixySidebar} aria-label="Chat Twitch e Watch Party">
              <div className={styles.twixySideTabBar} role="tablist" aria-label="Pannello laterale Twitch">
                <span
                  className={`${styles.twixySideTabSlider} ${twitchSidebarTab === 'party' ? styles.twixySideTabSliderParty : ''}`}
                  aria-hidden="true"
                />
                <button
                  type="button"
                  role="tab"
                  aria-selected={twitchSidebarTab === 'chat'}
                  className={`${styles.twixySideTabBtn} ${twitchSidebarTab === 'chat' ? styles.twixySideTabBtnActive : ''}`}
                  onClick={() => setTwitchSidebarTab('chat')}
                >
                  <MessageSquare size={13} />
                  <span>Chat Twitch</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={twitchSidebarTab === 'party'}
                  className={`${styles.twixySideTabBtn} ${twitchSidebarTab === 'party' ? styles.twixySideTabBtnActive : ''}`}
                  onClick={() => setTwitchSidebarTab('party')}
                >
                  <Users size={13} />
                  <span>Watch Party</span>
                  {wpState?.connected ? (
                    <span className={styles.twixySideTabBadge}>{wpState.peers.length}</span>
                  ) : null}
                </button>
              </div>

              <div className={styles.twixySideTabBody}>
                {twitchSidebarTab === 'chat' ? (
                  <TwitchChatPanel
                    channel={target.mediaId}
                    embedded
                  />
                ) : (
                  <div className={styles.twixyWpWrap}>
                    {wpState?.connected ? (
                      <>
                        <div className={styles.twixyWpCard}>
                          <div className={styles.twixyWpCardTop}>
                            <div className={styles.twixyWpStatusRow}>
                              <span className={styles.twixyWpLiveDot} />
                              <strong className={styles.twixyWpRoomTitle}>
                                Stanza {wpState.room_code || 'attiva'}
                              </strong>
                              <span className={styles.wpChatPeerPill}>{wpState.peers.length}</span>
                            </div>
                            <span className={styles.twixyWpRoleTag}>
                              {wpState.is_leader ? 'Host' : 'Ospite'}
                            </span>
                          </div>
                          <div className={styles.twixyWpBtnRow}>
                            <button
                              type="button"
                              className={styles.twixyWpActionBtn}
                              onClick={async () => {
                                const code = wpState.invite_token || wpState.room_code || '';
                                if (!code) return;
                                try {
                                  if (window.scena?.copyText) await window.scena.copyText(code);
                                  else await navigator.clipboard.writeText(code);
                                  setWpInviteCopied(true);
                                  window.setTimeout(() => setWpInviteCopied(false), 1800);
                                } catch { }
                              }}
                              title="Copia codice invito stanza"
                            >
                              {wpInviteCopied ? <Check size={13} /> : <Copy size={13} />}
                              <span>{wpInviteCopied ? 'Copiato' : 'Copia invito'}</span>
                            </button>
                            <button
                              type="button"
                              className={styles.twixyWpActionBtn}
                              onClick={() => navigate('/watch-party')}
                              title="Apri gestione completa Watch Party"
                            >
                              <ExternalLink size={13} />
                              <span>Gestisci</span>
                            </button>
                            <button
                              type="button"
                              className={`${styles.twixyWpActionBtn} ${styles.twixyWpLeaveBtn}`}
                              onClick={() => leaveRoom.mutate()}
                              disabled={leaveRoom.isPending}
                              title="Esci dalla stanza Watch Party"
                            >
                              <X size={13} />
                              <span>Esci</span>
                            </button>
                          </div>
                        </div>

                        <div className={styles.twixyWpChatCard}>
                          <div className={styles.twixyWpChatHeader}>
                            <span>Chat stanza</span>
                          </div>
                          <div ref={wpChatListRef} className={styles.wpChatMessages}>
                            {(wpState.chat_messages || []).length === 0 ? (
                              <p className={styles.sourceMeta}>
                                Nessun messaggio nella stanza. Scrivi qui per parlare con gli amici!
                              </p>
                            ) : (
                              (wpState.chat_messages || []).map((m) => (
                                <div
                                  key={m.id}
                                  className={`${styles.wpChatMsg} ${m.is_self ? styles.wpChatMsgSelf : ''}`}
                                >
                                  <div className={styles.wpChatMsgMeta}>
                                    <strong style={{ color: m.is_leader ? 'var(--accent-fg)' : 'var(--primary-text-color)' }}>
                                      {m.nick}
                                    </strong>
                                    {m.is_leader ? <span className={styles.wpChatLeaderTag}>Leader</span> : null}
                                  </div>
                                  <span className={styles.wpChatMsgText}>{m.text}</span>
                                </div>
                              ))
                            )}
                          </div>
                          <form className={styles.wpChatForm} onSubmit={handleSendWpChat}>
                            <input
                              type="text"
                              className={styles.wpChatInput}
                              value={wpChatDraft}
                              onChange={(e) => setWpChatDraft(e.target.value)}
                              placeholder="Scrivi nella stanza…"
                              maxLength={500}
                            />
                            <button
                              type="submit"
                              className="sc-btn-primary"
                              style={{ height: 32, padding: '0 10px' }}
                              disabled={!wpChatDraft.trim()}
                              aria-label="Invia messaggio"
                            >
                              <Send size={13} />
                            </button>
                          </form>
                        </div>
                      </>
                    ) : (
                      <div className={styles.twixyWpEmpty}>
                        <div className={styles.twixyWpCard}>
                          <strong className={styles.twixyWpRoomTitle}>Guarda insieme in Watch Party</strong>
                          <p className={styles.twixyWpSub}>
                            Crea una stanza per sincronizzare questa live con gli amici o inserisci un codice invito.
                          </p>
                          <input
                            type="text"
                            className={styles.wpChatInput}
                            value={wpNickDraft}
                            onChange={(e) => setWpNickDraft(e.target.value)}
                            placeholder="Il tuo nickname (opzionale)"
                            maxLength={24}
                          />
                          <button
                            type="button"
                            className="sc-btn-primary"
                            style={{ width: '100%', justifyContent: 'center', height: 34, fontSize: 12.5 }}
                            disabled={createRoom.isPending}
                            onClick={() => createRoom.mutate(wpNickDraft.trim() || 'Ospite')}
                          >
                            <Users size={14} />
                            <span>{createRoom.isPending ? 'Creazione…' : 'Crea stanza'}</span>
                          </button>
                        </div>

                        <div className={styles.twixyWpCard}>
                          <strong className={styles.twixyWpRoomTitle}>Hai già un invito?</strong>
                          <input
                            type="text"
                            className={styles.wpChatInput}
                            value={wpInviteDraft}
                            onChange={(e) => setWpInviteDraft(e.target.value)}
                            placeholder="Incolla codice o link invito…"
                          />
                          <button
                            type="button"
                            className="sc-btn-secondary"
                            style={{ width: '100%', justifyContent: 'center', height: 32, fontSize: 12 }}
                            disabled={joinRoom.isPending || !wpInviteDraft.trim()}
                            onClick={() =>
                              joinRoom.mutate({
                                invite: wpInviteDraft.trim(),
                                nickname: wpNickDraft.trim() || 'Ospite',
                              })
                            }
                          >
                            <span>{joinRoom.isPending ? 'Connessione…' : 'Entra nella stanza'}</span>
                          </button>
                        </div>

                        <button
                          type="button"
                          className="sc-btn-link"
                          style={{ fontSize: 12, alignSelf: 'center' }}
                          onClick={() => navigate('/watch-party')}
                        >
                          Apri pagina completa Watch Party →
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </aside>
          ) : null}

          {!isMiniMode && (!isTwitchLive || !showTwitchChat) && wpState?.connected && showWpChat ? (
            <aside className={`ft-card ${styles.wpChatPanel}`} aria-label="Chat WatchParty">
              <div className={styles.wpChatHeader}>
                <div className={styles.wpChatHeaderLeft}>
                  <MessageSquare size={14} />
                  <h2>Chat WatchParty</h2>
                  <span className={styles.wpChatPeerPill}>{wpState.peers.length}</span>
                </div>
                <button
                  type="button"
                  className={styles.wpChatCloseBtn}
                  onClick={() => setShowWpChat(false)}
                  title="Nascondi chat"
                  aria-label="Nascondi chat WatchParty"
                >
                  <X size={14} />
                </button>
              </div>
              <div ref={wpChatListRef} className={styles.wpChatMessages}>
                {(wpState.chat_messages || []).length === 0 ? (
                  <p className={styles.sourceMeta}>Nessun messaggio ancora nella stanza. Scrivi qui per parlare con gli altri!</p>
                ) : (
                  (wpState.chat_messages || []).map((m) => (
                    <div
                      key={m.id}
                      className={`${styles.wpChatMsg} ${m.is_self ? styles.wpChatMsgSelf : ''}`}
                    >
                      <div className={styles.wpChatMsgMeta}>
                        <strong style={{ color: m.is_leader ? 'var(--accent-fg)' : 'var(--primary-text-color)' }}>
                          {m.nick}
                        </strong>
                        {m.is_leader ? <span className={styles.wpChatLeaderTag}>Leader</span> : null}
                      </div>
                      <span className={styles.wpChatMsgText}>{m.text}</span>
                    </div>
                  ))
                )}
              </div>
              <form className={styles.wpChatForm} onSubmit={handleSendWpChat}>
                <input
                  type="text"
                  className={styles.wpChatInput}
                  value={wpChatDraft}
                  onChange={(e) => setWpChatDraft(e.target.value)}
                  placeholder="Scrivi nella stanza…"
                  maxLength={500}
                />
                <button
                  type="submit"
                  className="sc-btn-primary"
                  style={{ height: 32, padding: '0 10px' }}
                  disabled={!wpChatDraft.trim()}
                  aria-label="Invia messaggio"
                >
                  <Send size={13} />
                </button>
              </form>
            </aside>
          ) : null}

          {!isMiniMode ? (
            <>
              <YouTubeAuthModal
                open={showYtAuthModal}
                onClose={() => {
                  setShowYtAuthModal(false);
                  setYtAuthModalReason(undefined);
                }}
                reason={ytAuthModalReason}
                onSuccess={() => {
                  setYoutubeUseEmbedFallback(false);
                  streamQuery.refetch();
                  ytEngagementQuery.refetch();
                  ytCommentsQuery.refetch();
                }}
              />
              {showCastModal && castMediaPayload ? (
                <CastModal
                  media={castMediaPayload}
                  activeSession={castSession}
                  onSessionChange={setCastSession}
                  onClose={() => setShowCastModal(false)}
                />
              ) : null}
            </>
          ) : null}
        </div>
      )}

      {!isMiniMode && !isWpGuest && ((isTwitchOffline && showTwitchVodsFallback) || (target.source === 'twitch' && showTwitchVodsDrawer)) ? (
        <section ref={vodSectionRef} className={`ft-card ${styles.episodeSection}`}>
          <div className={styles.episodeHeader}>
            <h2>VOD disponibili di {target.mediaId}</h2>
            {showTwitchVodsDrawer ? (
              <button
                type="button"
                className="sc-btn-secondary"
                style={{ height: 28, padding: '0 8px', fontSize: 12 }}
                onClick={() => setShowTwitchVodsDrawer(false)}
              >
                <X size={13} />
                Chiudi VOD
              </button>
            ) : null}
          </div>
          {twitchVodsQuery.isLoading ? (
            <p className={styles.sourceMeta}>Caricamento VOD…</p>
          ) : (twitchVodsQuery.data?.vods.length || 0) === 0 ? (
            <p className={styles.sourceMeta}>Nessun VOD pubblico trovato per questo canale.</p>
          ) : (
            <div className={styles.vodGrid}>
              {twitchVodsQuery.data?.vods.map((vod) => {
                const vodBmId = `twitch:vod:${vod.id}`;
                const vodSaved = savedBookmarkIds.has(vodBmId);
                return (
                  <MediaCard
                    key={vod.id}
                    title={vod.title}
                    subtitle={vod.game || vod.display_name}
                    meta={vod.created_at}
                    thumbnailUrl={vod.thumbnail_url}
                    badgeText={formatDuration(vod.duration)}
                    isBookmarked={vodSaved}
                    onToggleBookmark={() => {
                      if (vodSaved) {
                        removeBookmark.mutate(vodBmId);
                      } else {
                        upsertBookmark.mutate({
                          id: vodBmId,
                          source: 'twitch',
                          media_id: target.mediaId,
                          title: vod.title,
                          aspect: '16:9',
                          cover_url: vod.thumbnail_url,
                          duration_sec: vod.duration,
                          category: 'saved',
                          extra: {
                            vodId: vod.id,
                            channel: target.mediaId,
                            displayName: vod.display_name,
                            game: vod.game,
                            createdAt: vod.created_at,
                            kind: 'vod',
                          },
                        });
                      }
                    }}
                    onOpen={() => {
                      setShowTwitchVodsDrawer(false);
                      navigate(
                        buildPlayerUrl({
                          source: 'twitch',
                          mediaId: target.mediaId,
                          vodId: vod.id,
                          title: vod.title,
                          subtitle: `${vod.display_name || target.mediaId} · VOD Twitch`,
                          coverUrl: vod.thumbnail_url,
                        })
                      );
                    }}
                  />
                );
              })}
            </div>
          )}
        </section>
      ) : null}

      {!isMiniMode && !isTwitchLive ? (
        <section className={`ft-card ${styles.metaCard}`}>
          <div className={styles.metaTop}>
            <div className={styles.metaTextCol}>
              <h1>{streamQuery.data?.title || target.title}</h1>
              <p className={styles.sourceMeta}>
                {getSourceLabel(target.source)}
                {target.source === 'youtube' && (streamQuery.data?.channelId || streamQuery.data?.subtitle || target.subtitle) ? (
                  <>
                    {' · '}
                    <button
                      type="button"
                      className="sc-btn-link"
                      style={{ fontSize: 'inherit', padding: 0 }}
                      onClick={() =>
                        navigate(
                          `/youtube?channel=${encodeURIComponent(
                            streamQuery.data?.channelId || streamQuery.data?.subtitle || target.subtitle || ''
                          )}`
                        )
                      }
                      title="Apri il profilo del canale YouTube"
                    >
                      {streamQuery.data?.subtitle || target.subtitle}
                    </button>
                  </>
                ) : streamQuery.data?.subtitle ? (
                  ` · ${streamQuery.data.subtitle}`
                ) : target.subtitle ? (
                  ` · ${target.subtitle}`
                ) : (
                  ''
                )}
              </p>
            </div>

            {target.source === 'youtube' ? (
              <div className={styles.ytActionsRow}>
                <div className={styles.ytRateGroup} role="group" aria-label="Valutazione video YouTube">
                  <button
                    type="button"
                    className={`${styles.ytRateBtn} ${currentYtRating === 'like' ? styles.ytRateBtnActive : ''}`}
                    onClick={() => handleRateYouTube('like')}
                    disabled={rateVideo.isPending}
                    title="Mi piace"
                    aria-pressed={currentYtRating === 'like'}
                  >
                    <ThumbsUp size={15} fill={currentYtRating === 'like' ? 'currentColor' : 'none'} />
                    <span>{currentYtLikeText || 'Mi piace'}</span>
                  </button>
                  <span className={styles.ytRateDivider} aria-hidden="true" />
                  <button
                    type="button"
                    className={`${styles.ytRateBtn} ${currentYtRating === 'dislike' ? styles.ytRateBtnActive : ''}`}
                    onClick={() => handleRateYouTube('dislike')}
                    disabled={rateVideo.isPending}
                    title="Non mi piace"
                    aria-label="Non mi piace"
                    aria-pressed={currentYtRating === 'dislike'}
                  >
                    <ThumbsDown size={15} fill={currentYtRating === 'dislike' ? 'currentColor' : 'none'} />
                  </button>
                </div>
                {!streamQuery.data?.isLive ? (
                  <button type="button" className={ytDownloadOpen ? 'sc-btn-primary' : 'sc-btn-secondary'} style={{ height: 34, fontSize: 12.5 }} onClick={() => void handleToggleYtDownloadPanel()} title="Scarica video in MP4 o audio in MP3">
                    <Download size={14} />Scarica
                  </button>
                ) : null}
              </div>
            ) : null}

            {canTrackReleases ? (
              <button
                type="button"
                className={isTrackingReleases ? 'sc-btn-primary' : 'sc-btn-secondary'}
                style={{ height: 32, fontSize: 12, flexShrink: 0 }}
                onClick={handleToggleTrackReleases}
                title="Traccia nuove uscite ed episodi nella sezione Bookmark"
              >
                {isTrackingReleases ? <BellRing size={14} /> : <Bell size={14} />}
                {isTrackingReleases ? 'Tracking attivo' : 'Segui nuovi episodi'}
              </button>
            ) : null}
          </div>

          {ytRatingErr ? (
            <p style={{ fontSize: 12, color: 'var(--destructive-color)' }}>{ytRatingErr}</p>
          ) : null}

          {target.source === 'youtube' && (ytDownloadOpen || (ytDownloadProgress && ytDownloadProgress.videoId === ytVideoId)) ? (
            <div className={styles.ytDownloadPanel} role="region" aria-label="Scarica video YouTube">
              <div className={styles.ytDownloadHeader}>
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontWeight: 600, fontSize: 13 }}><Download size={14} />Scarica da YouTube</span>
                <button type="button" className="sc-btn-secondary" style={{ height: 24, padding: '0 6px' }} onClick={() => { setYtDownloadOpen(false); if (ytDownloadProgress && ['completed', 'error', 'canceled'].includes(ytDownloadProgress.status)) setYtDownloadProgress(null); }} aria-label="Chiudi pannello download">
                  <X size={12} />
                </button>
              </div>
              {ytDownloadOpen ? (
                <>
                  <div className={styles.ytDownloadRow}>
                    <div style={{ display: 'flex', gap: 6 }}>
                      <button type="button" className={ytDownloadFormat === 'mp4' ? 'sc-btn-primary' : 'sc-btn-secondary'} style={{ height: 30, fontSize: 12 }} onClick={() => setYtDownloadFormat('mp4')}><Film size={13} />MP4 (Video)</button>
                      <button type="button" className={ytDownloadFormat === 'mp3' ? 'sc-btn-primary' : 'sc-btn-secondary'} style={{ height: 30, fontSize: 12 }} onClick={() => setYtDownloadFormat('mp3')}><Music size={13} />MP3 (Audio)</button>
                    </div>
                    {ytDownloadFormat === 'mp4' ? (
                      <select className={styles.select} aria-label="Qualità MP4" value={ytDownloadQuality} onChange={(e) => setYtDownloadQuality(e.target.value)} disabled={ytDownloadLoadingOpts}>
                        {(ytDownloadOpts?.video_qualities || []).length > 0 ? (
                          ytDownloadOpts!.video_qualities.map((q) => (
                            <option key={q.label} value={q.label}>{q.label}{q.requires_ffmpeg && !ytDownloadOpts?.has_ffmpeg ? ' (richiede FFmpeg)' : ''}</option>
                          ))
                        ) : (
                          <option value="1080p">{ytDownloadLoadingOpts ? 'Caricamento qualità…' : 'Migliore disponibile'}</option>
                        )}
                      </select>
                    ) : null}
                    <button type="button" className="sc-btn-primary" style={{ height: 30, fontSize: 12 }} disabled={ytDownloadLoadingOpts || ytDownloadProgress?.status === 'downloading' || ytDownloadProgress?.status === 'converting'} onClick={() => void handleStartYtDownload(false)}>
                      <Download size={13} />Scarica in Download
                    </button>
                    <button type="button" className="sc-btn-secondary" style={{ height: 30, fontSize: 12 }} disabled={ytDownloadLoadingOpts || ytDownloadProgress?.status === 'downloading' || ytDownloadProgress?.status === 'converting'} onClick={() => void handleStartYtDownload(true)}>
                      <FolderOpen size={13} />Scegli cartella…
                    </button>
                  </div>
                  {ytDownloadOpts && !ytDownloadOpts.has_ffmpeg ? (
                    <p style={{ fontSize: 11.5, color: 'var(--tertiary-text-color)', margin: 0 }}>
                      FFmpeg non rilevato sul PC: i video MP4 progressivi funzionano subito; per MP3 o 1080p HD installa FFmpeg con <code>winget install Gyan.FFmpeg</code>.
                    </p>
                  ) : null}
                </>
              ) : null}
              {ytDownloadErr ? <p style={{ fontSize: 12, color: 'var(--destructive-color)', margin: 0 }}>{ytDownloadErr}</p> : null}
              {ytDownloadProgress && ytDownloadProgress.videoId === ytVideoId ? (
                <div className={styles.ytDownloadProgressBox}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, fontSize: 12 }}>
                    <span>{ytDownloadProgress.message}</span>
                    {ytDownloadProgress.status === 'downloading' || ytDownloadProgress.status === 'converting' ? (
                      <button type="button" className="sc-btn-secondary" style={{ height: 24, padding: '0 8px', fontSize: 11 }} onClick={() => void window.scena?.youtube?.cancelDownload?.(ytDownloadProgress.downloadId)}>Annulla</button>
                    ) : null}
                  </div>
                  {ytDownloadProgress.status === 'downloading' || ytDownloadProgress.status === 'converting' ? (
                    <div className={styles.ytDownloadBarTrack}><div className={styles.ytDownloadBarFill} style={{ width: `${Math.max(4, Math.min(100, ytDownloadProgress.progress || 0))}%` }} /></div>
                  ) : null}
                  {ytDownloadProgress.status === 'completed' && ytDownloadProgress.filePath ? (
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                      <button type="button" className="sc-btn-primary" style={{ height: 28, fontSize: 12 }} onClick={() => void window.scena?.openPath?.(ytDownloadProgress.filePath!)}><Play size={12} />Apri file</button>
                      <button type="button" className="sc-btn-secondary" style={{ height: 28, fontSize: 12 }} onClick={() => void window.scena?.showItemInFolder?.(ytDownloadProgress.filePath!)}><FolderOpen size={12} />Apri cartella</button>
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
          ) : null}

          {streamQuery.data?.description || scDetailQuery.data?.title?.plot ? (
            <p className={styles.description}>
              {streamQuery.data?.description || scDetailQuery.data?.title?.plot}
            </p>
          ) : null}
        </section>
      ) : null}

      {/* Commenti YouTube (lettura e pubblicazione) */}
      {!isMiniMode && target.source === 'youtube' ? (
        <section className={`ft-card ${styles.commentsSection}`} aria-label="Commenti YouTube">
          <div className={styles.commentsHeader}>
            <h2>
              Commenti
              {ytCommentsQuery.data?.total_text
                ? ` (${ytCommentsQuery.data.total_text})`
                : allYtComments.length > 0
                  ? ` (${allYtComments.length})`
                  : ''}
            </h2>
            {!ytAuthenticated ? (
              <button
                type="button"
                className="sc-btn-secondary"
                style={{ height: 30, fontSize: 12 }}
                onClick={() => {
                  setYtAuthModalReason('Accedi al tuo account YouTube per commentare e mettere Mi piace.');
                  setShowYtAuthModal(true);
                }}
              >
                Accedi per commentare
              </button>
            ) : null}
          </div>

          <form className={styles.commentForm} onSubmit={handlePostComment}>
            <input
              type="text"
              className={styles.commentInput}
              value={commentDraft}
              onChange={(e) => setCommentDraft(e.target.value)}
              placeholder={
                ytAuthenticated
                  ? 'Aggiungi un commento pubblico su YouTube…'
                  : 'Accedi a YouTube per scrivere un commento…'
              }
              maxLength={2000}
              disabled={postComment.isPending}
            />
            <button
              type="submit"
              className="sc-btn-primary"
              style={{ height: 36 }}
              disabled={postComment.isPending || !commentDraft.trim()}
            >
              <Send size={14} />
              {postComment.isPending ? 'Invio…' : 'Commenta'}
            </button>
          </form>

          {commentNotice ? (
            <p style={{ fontSize: 12, color: postComment.isError ? 'var(--destructive-color)' : 'var(--accent-fg)' }}>
              {commentNotice}
            </p>
          ) : null}

          {ytCommentsQuery.isLoading ? (
            <p className={styles.sourceMeta}>Caricamento commenti…</p>
          ) : ytCommentsQuery.error ? (
            <p className={styles.sourceMeta}>
              Impossibile caricare i commenti per questo video.
            </p>
          ) : allYtComments.length === 0 ? (
            <p className={styles.sourceMeta}>Nessun commento disponibile per questo video.</p>
          ) : (
            <div className={styles.commentsList}>
              {allYtComments.map((c) => (
                <div key={c.id} className={styles.commentRow}>
                  {c.avatar_url ? (
                    <img className={styles.commentAvatar} src={c.avatar_url} alt={c.author} loading="lazy" />
                  ) : (
                    <div className={styles.commentAvatar} />
                  )}
                  <div className={styles.commentBody}>
                    <div className={styles.commentMeta}>
                      <button
                        type="button"
                        className={styles.commentAuthorBtn}
                        onClick={() => {
                          if (c.author_id || c.author) {
                            navigate(`/youtube?channel=${encodeURIComponent(c.author_id || c.author)}`);
                          }
                        }}
                      >
                        {c.author}
                      </button>
                      {c.published_text ? <span>{c.published_text}</span> : null}
                      {c.is_pinned ? <span className={styles.pinnedTag}>Fissato</span> : null}
                    </div>
                    <p className={styles.commentText}>{c.text}</p>
                    <div className={styles.commentActionsRow}>
                      <button type="button" className={`${styles.commentActionBtn} ${(commentLikeState[c.id]?.liked ?? Boolean(c.is_liked)) ? styles.commentActionBtnActive : ''}`} onClick={() => void handleLikeComment(c)} title="Mi piace al commento" aria-pressed={commentLikeState[c.id]?.liked ?? Boolean(c.is_liked)}>
                        <ThumbsUp size={12} fill={(commentLikeState[c.id]?.liked ?? Boolean(c.is_liked)) ? 'currentColor' : 'none'} />
                        <span>{commentLikeState[c.id]?.countText ?? c.likes_text ?? ''}</span>
                      </button>
                      <button type="button" className={styles.commentActionBtn} onClick={() => { setReplyOpenFor((cur) => (cur === c.id ? null : c.id)); setReplyDraft(''); setReplyInlineErr(''); }}>
                        <CornerDownRight size={12} /><span>Rispondi</span>
                      </button>
                      {(c.can_delete || c.is_own || Boolean(c.delete_action) || c.id.startsWith('local_')) ? (
                        <button
                          type="button"
                          className={styles.commentActionBtn}
                          style={{ color: 'var(--destructive-color, #ef4444)' }}
                          disabled={deletingCommentId === c.id}
                          onClick={() => void handleDeleteComment(c)}
                          title="Elimina questo commento"
                        >
                          <Trash2 size={12} />
                          <span>{deletingCommentId === c.id ? 'Elimino…' : 'Elimina'}</span>
                        </button>
                      ) : null}
                      {(c.reply_count && c.reply_count > 0) || (repliesByComment[c.id]?.length || 0) > 0 ? (
                        <button type="button" className={styles.commentRepliesToggle} onClick={() => void handleToggleReplies(c, false)}>
                          {expandedReplies[c.id] ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
                          <span>{expandedReplies[c.id] ? 'Nascondi risposte' : `Mostra risposte (${Math.max(c.reply_count || 0, repliesByComment[c.id]?.length || 0)})`}</span>
                        </button>
                      ) : null}
                    </div>
                    {replyOpenFor === c.id ? (
                      <>
                        <form className={styles.replyForm} onSubmit={(ev) => void handleSubmitReply(ev, c)}>
                          <input type="text" className={styles.commentInput} value={replyDraft} onChange={(ev) => setReplyDraft(ev.target.value)} placeholder={`Rispondi a ${c.author}…`} maxLength={1500} disabled={replySubmitting} />
                          <button type="submit" className="sc-btn-primary" style={{ height: 32, padding: '0 10px', fontSize: 12 }} disabled={replySubmitting || !replyDraft.trim()}>{replySubmitting ? 'Invio…' : 'Invia'}</button>
                          <button type="button" className="sc-btn-secondary" style={{ height: 32, padding: '0 8px', fontSize: 12 }} onClick={() => { setReplyOpenFor(null); setReplyInlineErr(''); }}>Annulla</button>
                        </form>
                        {replyInlineErr ? (
                          <p style={{ fontSize: 12, color: 'var(--destructive-color)', margin: '6px 0 0' }}>{replyInlineErr}</p>
                        ) : null}
                      </>
                    ) : null}
                    {expandedReplies[c.id] ? (
                      <div className={styles.repliesList}>
                        {repliesLoadingByComment[c.id] && !(repliesByComment[c.id]?.length) ? (
                          <p className={styles.sourceMeta}>Caricamento risposte…</p>
                        ) : repliesErrorByComment[c.id] ? (
                          <p style={{ fontSize: 12, color: 'var(--destructive-color)', margin: 0 }}>{repliesErrorByComment[c.id]}</p>
                        ) : (repliesByComment[c.id]?.length || 0) === 0 ? (
                          <p className={styles.sourceMeta}>Nessuna risposta caricata.</p>
                        ) : (
                          <>
                            {(repliesByComment[c.id] || []).map((rep) => {
                              const repLiked = commentLikeState[rep.id]?.liked ?? Boolean(rep.is_liked);
                              const repCount = commentLikeState[rep.id]?.countText ?? rep.likes_text ?? '';
                              return (
                                <div key={rep.id} className={styles.replyRow}>
                                  {rep.avatar_url ? <img className={styles.replyAvatar} src={rep.avatar_url} alt={rep.author} loading="lazy" /> : <div className={styles.replyAvatar} />}
                                  <div className={styles.commentBody}>
                                    <div className={styles.commentMeta}>
                                      <button type="button" className={styles.commentAuthorBtn} onClick={() => { if (rep.author_id || rep.author) navigate(`/youtube?channel=${encodeURIComponent(rep.author_id || rep.author)}`); }}>{rep.author}</button>
                                      {rep.published_text ? <span>{rep.published_text}</span> : null}
                                    </div>
                                    <p className={styles.commentText}>{rep.text}</p>
                                    <div className={styles.commentActionsRow}>
                                      <button type="button" className={`${styles.commentActionBtn} ${repLiked ? styles.commentActionBtnActive : ''}`} onClick={() => void handleLikeComment(rep)} title="Mi piace alla risposta" aria-pressed={repLiked}>
                                        <ThumbsUp size={11} fill={repLiked ? 'currentColor' : 'none'} /><span>{repCount}</span>
                                      </button>
                                      {(rep.can_delete || rep.is_own || Boolean(rep.delete_action) || rep.id.startsWith('local_')) ? (
                                        <button
                                          type="button"
                                          className={styles.commentActionBtn}
                                          style={{ color: 'var(--destructive-color, #ef4444)' }}
                                          disabled={deletingCommentId === rep.id}
                                          onClick={() => void handleDeleteComment(rep, c.id)}
                                          title="Elimina questa risposta"
                                        >
                                          <Trash2 size={11} />
                                          <span>{deletingCommentId === rep.id ? 'Elimino…' : 'Elimina'}</span>
                                        </button>
                                      ) : null}
                                    </div>
                                  </div>
                                </div>
                              );
                            })}
                            {repliesContinuationByComment[c.id] ? (
                              <button type="button" className={styles.commentRepliesToggle} disabled={Boolean(repliesLoadingByComment[c.id])} onClick={() => void handleToggleReplies(c, true)}>
                                {repliesLoadingByComment[c.id] ? 'Caricamento…' : 'Carica altre risposte'}
                              </button>
                            ) : null}
                          </>
                        )}
                      </div>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      ) : null}

      {!isMiniMode && !isWpGuest && target.source === 'movies_tv' && scDetailQuery.data?.title?.seasons && scDetailQuery.data.title.seasons.length > 0 ? (
        <section className={`ft-card ${styles.episodeSection}`}>
          <div className={styles.episodeHeader}>
            <h2>Episodi</h2>
            <select
              className={styles.select}
              aria-label="Seleziona stagione"
              value={target.seasonNumber || scDetailQuery.data.title.current_season || 1}
              onChange={(e) => {
                const sn = Number(e.target.value);
                navigate(
                  buildPlayerUrl({
                    ...target,
                    mediaType: 'tv',
                    seasonNumber: sn,
                    episodeId: undefined,
                    episodeNumber: undefined,
                  })
                );
              }}
            >
              {scDetailQuery.data.title.seasons.map((s) => (
                <option key={s.id} value={s.number}>
                  {s.name || `Stagione ${s.number}`} ({s.episodes_count} ep.)
                </option>
              ))}
            </select>
          </div>

          <div className={styles.episodeGrid}>
            {scDetailQuery.data.title.episodes.map((ep) => {
              const active = ep.id === target.episodeId;
              const sn = target.seasonNumber || scDetailQuery.data.title.current_season || 1;
              return (
                <button
                  key={ep.id}
                  type="button"
                  className={`${styles.episodeBtn} ${active ? styles.episodeBtnActive : ''}`}
                  onClick={() =>
                    navigate(
                      buildPlayerUrl({
                        ...target,
                        mediaType: 'tv',
                        seasonNumber: sn,
                        episodeId: ep.id,
                        episodeNumber: ep.number,
                        subtitle: `S${String(sn).padStart(2, '0')} E${String(ep.number).padStart(2, '0')} · ${ep.name}`,
                      })
                    )
                  }
                >
                  <span className={styles.episodeNum}>
                    S{String(sn).padStart(2, '0')} E{String(ep.number).padStart(2, '0')}
                  </span>
                  <span className={styles.episodeTitle}>{ep.name}</span>
                </button>
              );
            })}
          </div>
        </section>
      ) : null}

      {!isMiniMode && !isWpGuest && target.source === 'anime' && (animeEpisodesQuery.data?.episodes.length || 0) > 0 ? (
        <section className={`ft-card ${styles.episodeSection}`}>
          <div className={styles.episodeHeader}>
            <h2>Episodi ({animeEpisodesQuery.data?.episodes.length})</h2>
            <select
              className={styles.select}
              aria-label="Lingua anime"
              value={target.lang || 'SUB_ITA'}
              onChange={(e) =>
                navigate(
                  buildPlayerUrl({
                    ...target,
                    lang: e.target.value,
                  })
                )
              }
            >
              <option value="SUB_ITA">SUB ITA</option>
              <option value="DUB_ITA">DUB ITA</option>
            </select>
          </div>

          <div className={styles.episodeGrid}>
            {animeEpisodesQuery.data?.episodes.map((ep) => {
              const active = ep.number === (target.episodeNumber || 1);
              return (
                <button
                  key={ep.id || ep.number}
                  type="button"
                  className={`${styles.episodeBtn} ${active ? styles.episodeBtnActive : ''}`}
                  onClick={() =>
                    navigate(
                      buildPlayerUrl({
                        ...target,
                        episodeNumber: ep.number,
                        mediaId: `${target.slug || target.mediaId.split(':')[0]}:${ep.number}`,
                      })
                    )
                  }
                >
                  <span className={styles.episodeNum}>Episodio {ep.number}</span>
                  <span className={styles.episodeTitle}>{ep.title}</span>
                </button>
              );
            })}
          </div>
        </section>
      ) : null}

      {!isMiniMode && target.source === 'sport' && sportDetails && (sportDetails.stats.length > 0 || sportDetails.events.length > 0) ? (
        <section className={`ft-card ${styles.episodeSection}`}>
          <h2>Statistiche &amp; Cronaca Live (VAZN)</h2>
          {sportDetails.stats.length > 0 ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {sportDetails.stats.slice(0, 12).map((st, idx) => (
                <div
                  key={idx}
                  style={{
                    display: 'grid',
                    gridTemplateColumns: '64px 1fr 64px',
                    gap: 8,
                    padding: '6px 10px',
                    borderRadius: 4,
                    backgroundColor: 'var(--search-bar-color)',
                    fontSize: 12,
                  }}
                >
                  <strong className="tabular-nums">{String(st.home ?? st.home_value ?? '-')}</strong>
                  <span style={{ textAlign: 'center', color: 'var(--secondary-text-color)' }}>
                    {String(st.name ?? st.label ?? st.type ?? 'Stat')}
                  </span>
                  <strong className="tabular-nums" style={{ textAlign: 'right' }}>
                    {String(st.away ?? st.away_value ?? '-')}
                  </strong>
                </div>
              ))}
            </div>
          ) : null}
          {sportDetails.events.length > 0 ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              {sportDetails.events.slice(0, 15).map((ev, idx) => (
                <div
                  key={idx}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    padding: '5px 8px',
                    borderRadius: 4,
                    backgroundColor: 'var(--search-bar-color)',
                    fontSize: 12,
                  }}
                >
                  <span className="tabular-nums" style={{ color: 'var(--accent-fg)', minWidth: 34 }}>
                    {String(ev.minute ?? ev.time ?? '')}
                  </span>
                  <strong>{String(ev.player ?? ev.text ?? ev.type ?? 'Evento')}</strong>
                  <span style={{ marginLeft: 'auto', color: 'var(--tertiary-text-color)' }}>
                    {String(ev.type ?? ev.kind ?? '')}
                  </span>
                </div>
              ))}
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}

