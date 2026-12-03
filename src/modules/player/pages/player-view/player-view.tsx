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
  Copy,
  ExternalLink,
  Film,
  FolderOpen,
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
  Settings,
  ThumbsDown,
  ThumbsUp,
  Users,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { TwitchChatPanel, TwixySettingsModal } from '@/modules/twitch';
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
  ISportMatchDetails,
  ITwitchClipResult,
  IYouTubeComment,
  YouTubeRating,
} from '@/shared/types/scena.types';
import { formatDuration, getSourceLabel } from '@/shared/utils/format';
import { CastModal } from '../../components/CastModal';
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

  // Sincronizza l'URL di /player nello store persistente (mantiene lo stesso target senza ricaricare al ritorno dal mini-player)
  useEffect(() => {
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
  const explicitCloseRef = useRef<boolean>(false);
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
  const [showTwixySettings, setShowTwixySettings] = useState(false);
  const [showYtAuthModal, setShowYtAuthModal] = useState(false);
  const [ytAuthModalReason, setYtAuthModalReason] = useState<string | undefined>(undefined);
  const [showCastModal, setShowCastModal] = useState(false);
  const [castSession, setCastSession] = useState<ICastSession | null>(null);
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
  const [showWpChat, setShowWpChat] = useState(false);
  const [wpChatDraft, setWpChatDraft] = useState('');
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
  const [ytRatingErr, setYtRatingErr] = useState('');
  const [commentDraft, setCommentDraft] = useState('');
  const [commentNotice, setCommentNotice] = useState('');
  const [localComments, setLocalComments] = useState<IYouTubeComment[]>([]);

  const { data: wpState } = useWatchPartyState();
  const isWpGuest = Boolean(wpState?.connected && !wpState.is_leader);
  const { sendMedia, sendControl, sendChat } = useWatchPartyActions();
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
  const { rateVideo, postComment } = useYouTubeMutations();

  const apiErr = streamQuery.error instanceof ScenaApiException ? streamQuery.error : null;
  const isTwitchOffline = target?.source === 'twitch' && apiErr?.code === 'CHANNEL_OFFLINE';
  const twitchVodsQuery = useTwitchVodsForPlayer(
    target?.source === 'twitch' ? target.mediaId : '',
    target?.source === 'twitch' && !isMiniMode && ((isTwitchOffline && showTwitchVodsFallback) || showTwitchVodsDrawer)
  );

  // Reset stato locale commenti/like al cambio video YouTube
  useEffect(() => {
    setLocalYtRating(null);
    setYtRatingErr('');
    setCommentDraft('');
    setCommentNotice('');
    setLocalComments([]);
  }, [ytVideoId]);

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
        const durSec = Number(found.duration_sec || 0);
        const alreadyFinished = durSec > 60 && savedSec >= durSec - 10;
        if (savedSec >= 8 && !alreadyFinished) {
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

    const readPosition = (): { cur: number; dur: number } => {
      if (isLive) return { cur: 0, dur: 0 };
      if (target.source === 'youtube' && ytTimeRef.current > 0 && (!videoRef.current || !videoRef.current.currentTime)) {
        return { cur: ytTimeRef.current, dur: Number(streamQuery.data?.durationSec || 0) };
      }
      const videoEl = videoRef.current;
      const cur = videoEl && Number.isFinite(videoEl.currentTime) ? videoEl.currentTime : 0;
      const dur =
        videoEl && Number.isFinite(videoEl.duration) && videoEl.duration > 0
          ? videoEl.duration
          : Number(streamQuery.data?.durationSec || 0);
      return { cur, dur };
    };

    const pushProgress = (allowWhenPromptOpen = false) => {
      if (!allowWhenPromptOpen && resumePromptPendingRef.current) return;
      const { cur, dur } = readPosition();
      const sendCur = resumePromptPendingRef.current ? 0 : cur;
      scenaClient
        .recordWatchHistory(buildPayload(sendCur, dur))
        .then((res) => {
          if (res.recorded) {
            queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all });
          }
        })
        .catch(() => { });
      if (target.source === 'youtube' && sendCur > 5) {
        scenaClient.reportYouTubePlayback(target.mediaId, Math.floor(sendCur)).catch(() => { });
      }
    };

    pushProgress(true);
    if (target.source === 'youtube') {
      scenaClient.reportYouTubePlayback(target.mediaId, 0).catch(() => { });
    }

    const videoEl = videoRef.current;
    const onImmediateSave = () => {
      if (isLive || resumePromptPendingRef.current) return;
      const { cur, dur } = readPosition();
      if (cur > 2) {
        scenaClient
          .recordWatchHistory(buildPayload(cur, dur, true))
          .then((res) => {
            if (res.recorded) {
              queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all });
            }
          })
          .catch(() => { });
        if (target.source === 'youtube') {
          scenaClient.reportYouTubePlayback(target.mediaId, Math.floor(cur)).catch(() => { });
        }
      }
    };

    if (!isLive && videoEl) {
      videoEl.addEventListener('pause', onImmediateSave);
      videoEl.addEventListener('seeked', onImmediateSave);
    }
    window.addEventListener('beforeunload', onImmediateSave);

    const timer = isLive ? null : window.setInterval(() => pushProgress(false), 10_000);

    return () => {
      if (timer !== null) window.clearInterval(timer);
      if (videoEl) {
        videoEl.removeEventListener('pause', onImmediateSave);
        videoEl.removeEventListener('seeked', onImmediateSave);
      }
      window.removeEventListener('beforeunload', onImmediateSave);
      if (!isLive && !resumePromptPendingRef.current) {
        const { cur, dur } = readPosition();
        if (cur > 2) {
          scenaClient
            .recordWatchHistory(buildPayload(cur, dur, true))
            .then(() => {
              queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all });
            })
            .catch(() => { });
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

  // Reset per-target overrides
  useEffect(() => {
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
  }, [target?.source, target?.mediaId, target?.episodeId, target?.episodeNumber, target?.vodId, setShowTwitchVodsFallback]);

  // Se l'utente apre una Serie TV senza episodeId, seleziona automaticamente il 1° episodio della stagione
  useEffect(() => {
    if (
      isPlayerRoute &&
      target?.source === 'movies_tv' &&
      !target.episodeId &&
      scDetailQuery.data?.title?.type === 'tv' &&
      scDetailQuery.data.title.episodes.length > 0
    ) {
      const firstEp = scDetailQuery.data.title.episodes[0];
      navigate(
        buildPlayerUrl({
          ...target,
          mediaType: 'tv',
          seasonNumber: scDetailQuery.data.title.current_season || 1,
          episodeId: firstEp.id,
          episodeNumber: firstEp.number,
          subtitle: `S${String(scDetailQuery.data.title.current_season || 1).padStart(2, '0')} E${String(firstEp.number).padStart(2, '0')} · ${firstEp.name}`,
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

  const bumpHud = useCallback(() => {
    setHudVisible(true);
    if (hudTimerRef.current !== null) {
      window.clearTimeout(hudTimerRef.current);
      hudTimerRef.current = null;
    }
    hudTimerRef.current = window.setTimeout(() => {
      if (!hudHoveringControlsRef.current) {
        setHudVisible(false);
      }
    }, 2000);
  }, []);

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
      const videoEl = videoRef.current;
      if (useYouTubeIframe && target?.source === 'youtube') {
        try {
          if (isPip && !forceEnter) {
            await window.scena?.youtube?.closePipWindow?.();
            setIsPip(false);
            return;
          }
          if (isPip && forceEnter) return;
          const startSec = Math.max(0, Math.floor(ytTimeRef.current || 0));
          const pipUrl =
            scenaClient.buildYouTubeEmbedBridgeUrl(target.mediaId, startSec, false) || youtubeEmbedSrc;
          if (pipUrl && window.scena?.youtube?.openPipWindow) {
            sendYtBridgeCommand({ cmd: 'pause' });
            const res = await window.scena.youtube.openPipWindow({
              embedUrl: pipUrl,
              title: streamQuery.data?.title || target.title,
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
      } catch {
        if (target?.source === 'youtube' && window.scena?.youtube?.openPipWindow) {
          const curSec = Math.max(0, Math.floor(videoEl.currentTime || 0));
          const pipUrl =
            scenaClient.buildYouTubeEmbedBridgeUrl(target.mediaId, curSec, false) || youtubeEmbedSrc;
          if (pipUrl) {
            videoEl.pause();
            const res = await window.scena.youtube.openPipWindow({
              embedUrl: pipUrl,
              title: streamQuery.data?.title || target.title,
            });
            if (res?.ok) setIsPip(true);
          }
        }
      }
    },
    [isPip, sendYtBridgeCommand, streamQuery.data?.title, target, useYouTubeIframe, youtubeEmbedSrc]
  );

  // Tasto esplicito "Chiudi": ferma lo stream e distrugge il player senza aprire il mini-player
  const handleClosePlayback = useCallback(() => {
    explicitCloseRef.current = true;
    const returnPath = target ? getModuleHomePath(target.source) : '/';
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => { });
    }
    if (document.pictureInPictureElement) {
      document.exitPictureInPicture().catch(() => { });
    }
    window.scena?.youtube?.closePipWindow?.().catch(() => { });
    setIsPip(false);
    closePlayback();
    if (isPlayerRoute) {
      navigate(returnPath);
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
    }
  }, [isPlayerRoute, target, playerExitBehavior, closePlayback, handleTogglePip]);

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

  // Montaggio media su HTML5 <video> + hls.js (+ <audio> per YouTube split adaptive)
  useEffect(() => {
    const videoEl = videoRef.current;
    const audioEl = audioRef.current;
    if (!videoEl || !effectiveUrl || useYouTubeIframe) return;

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
            liveSyncDuration: 4.0,
            liveMaxLatencyDuration: 9.0,
            liveDurationInfinity: true,
            maxLiveSyncPlaybackRate: 1.0,
            backBufferLength: 20,
            maxBufferLength: 16,
            maxMaxBufferLength: 30,
            maxBufferHole: 0.6,
            highBufferWatchdogPeriod: 3,
            nudgeOffset: 0.2,
            nudgeMaxRetry: 10,
            fragLoadingMaxRetry: 6,
            levelLoadingMaxRetry: 6,
            capLevelToPlayerSize: false,
            abrEwmaDefaultEstimate: 20_000_000,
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
      setIsPlaying(true);
      if (streamType === 'split' && audioEl && audioUrl) {
        if (Math.abs(audioEl.currentTime - videoEl.currentTime) > 0.25) {
          audioEl.currentTime = videoEl.currentTime;
        }
        audioEl.play().catch(() => { });
      }
      if (isLeaderConnected && !suppressSyncRef.current) {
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
      setIsPlaying(false);
      if (videoEl.playbackRate !== 1) videoEl.playbackRate = 1;
      if (streamType === 'split' && audioEl) {
        audioEl.pause();
      }
      if (isLeaderConnected && !suppressSyncRef.current) {
        sendControlRef.current.mutate({
          action: 'pause',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: true,
        });
      }
    };

    const onTimeUpdate = () => {
      setCurrentTime(videoEl.currentTime || 0);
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
      if (isLeaderConnected && !suppressSyncRef.current) {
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
    const curPaused = useYouTubeIframe ? ytPausedRef.current : Boolean(videoEl ? videoEl.paused : false);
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
        ytTimeRef.current = curTime;
        ytTimeAtRef.current = now;
        setCurrentTime(curTime);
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
  }, []);

  const handleTogglePlay = useCallback(() => {
    if (isWpGuest) return;
    bumpHud();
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
  }, [bumpHud, isWpGuest, snapToLiveEdge, streamQuery.data?.isLive, useYouTubeIframe, sendYtBridgeCommand]);

  const handleSeekRelative = useCallback(
    (deltaSec: number) => {
      if (isWpGuest) return;
      bumpHud();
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

  // Fullscreen & scorciatoie tastiera (attive solo quando si è sulla pagina /player)
  useEffect(() => {
    const onFsChange = () => {
      hudHoveringControlsRef.current = false;
      setIsFullscreen(Boolean(document.fullscreenElement));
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
      } else if (e.key.toLowerCase() === 'm' && !useYouTubeIframe) {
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

  // Ascolta la chiusura della finestra PiP flottante YouTube
  useEffect(() => {
    const off = window.scena?.youtube?.onPipClosed?.((payload) => {
      setIsPip(false);
      const sec = Number(payload?.time || 0);
      if (!isPlayerRoute && playerExitBehavior === 'system_pip') {
        closePlayback();
        return;
      }
      if (sec > 0) {
        ytTimeRef.current = sec;
        ytTimeAtRef.current = Date.now();
        if (useYouTubeIframe) {
          sendYtBridgeCommand({ cmd: 'seek', sec, paused: false, forceSeek: true });
        } else if (videoRef.current) {
          videoRef.current.currentTime = sec;
          videoRef.current.play().catch(() => { });
        }
      }
    });
    return () => {
      off?.();
    };
  }, [closePlayback, isPlayerRoute, playerExitBehavior, useYouTubeIframe, sendYtBridgeCommand]);

  // Chiude eventuale finestra PiP YouTube quando cambia video
  useEffect(() => {
    return () => {
      window.scena?.youtube?.closePipWindow?.().catch(() => { });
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
      if (!c || seen.has(c.id)) continue;
      seen.add(c.id);
      merged.push(c);
    }
    return merged;
  }, [localComments, ytCommentsQuery.data?.comments]);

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
  const ytAuthenticated = Boolean(ytEngagementQuery.data?.authenticated);

  const handleRateYouTube = (kind: 'like' | 'dislike') => {
    if (!ytVideoId) return;
    if (!ytAuthenticated) {
      setYtAuthModalReason('Accedi al tuo account YouTube per mettere Mi piace o Non mi piace.');
      setShowYtAuthModal(true);
      return;
    }
    const nextRating: YouTubeRating = currentYtRating === kind ? 'none' : kind;
    setYtRatingErr('');
    setLocalYtRating(nextRating);
    rateVideo.mutate(
      { videoId: ytVideoId, rating: nextRating },
      {
        onError: (err) => {
          setLocalYtRating(null);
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



  const isTwitchLive = target.source === 'twitch' && !target.vodId;
  const isTwitchVod = target.source === 'twitch' && Boolean(target.vodId);
  const hidePlayerCursor =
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
    !isMiniMode &&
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
    : styles.page;

  const miniInlineStyle =
    isMiniMode && !isMiniHiddenForSystemPip
      ? miniPlayerPos
        ? { left: miniPlayerPos.x, top: miniPlayerPos.y }
        : { right: 20, bottom: 20 }
      : undefined;

  return (
    <div className={rootClassName} style={miniInlineStyle}>
      {!isMiniMode ? <WatchPartyBar state={wpState} /> : null}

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
          onMouseMove={!isMiniMode ? bumpHud : undefined}
          onMouseEnter={!isMiniMode ? bumpHud : undefined}
        >
          <div className={styles.playerColumn}>
            <div
              className={`${styles.playerFrame} ${hidePlayerCursor ? styles.playerCursorHidden : ''}`}
              onMouseMove={!isMiniMode ? bumpHud : undefined}
              onMouseEnter={!isMiniMode ? bumpHud : undefined}
              onMouseLeave={() => {
                if (!isMiniMode && !isFullscreen) setHudVisible(true);
              }}
            >
              {useYouTubeIframe ? (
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
                    ref={videoRef}
                    className={styles.video}
                    playsInline
                    onClick={isMiniMode || isWpGuest ? undefined : handleTogglePlay}
                    onDoubleClick={isMiniMode ? undefined : handleToggleFullscreen}
                  />
                  <audio ref={audioRef} className={styles.hiddenAudio} />
                </>
              )}

              {/* Overlay Mini-Player trascinabile (visibile fuori da /player su tutti i moduli) */}
              {isMiniMode && !isMiniHiddenForSystemPip ? (
                <div
                  className={`${styles.miniPlayerOverlay} ${!isPlaying ? styles.miniPlayerOverlayVisible : ''}`}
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
                        onClick={() => {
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

            {!isMiniMode ? (
              <div
                className={`${styles.controlsBar} ${hideFsControls ? styles.controlsBarHidden : ''}`}
                onMouseEnter={() => {
                  hudHoveringControlsRef.current = true;
                  setHudVisible(true);
                }}
                onMouseLeave={() => {
                  hudHoveringControlsRef.current = false;
                  bumpHud();
                }}
              >
                {!useYouTubeIframe ? (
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

                    {!useYouTubeIframe ? (
                      <>
                        <button
                          type="button"
                          className={styles.ctrlBtn}
                          onClick={() => setMuted(!muted)}
                          aria-label={muted ? 'Riattiva audio' : 'Disattiva audio'}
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

                    <button
                      type="button"
                      className={`${styles.wpMiniPill} ${wpState?.connected ? styles.wpMiniPillActive : ''}`}
                      onClick={() => navigate('/watch-party')}
                    >
                      <Users size={14} />
                      {wpState?.connected ? `${wpState.peers.length} in stanza` : 'WatchParty'}
                    </button>

                    {wpState?.connected ? (
                      <button
                        type="button"
                        className={`${styles.ctrlBtn} ${showWpChat ? styles.ctrlBtnActive : ''}`}
                        onClick={() => setShowWpChat((v) => !v)}
                        title="Chat WatchParty"
                      >
                        <MessageSquare size={14} />
                        Chat WP
                      </button>
                    ) : null}

                    {target.source === 'twitch' ? (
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
                        <button
                          type="button"
                          className={styles.ctrlBtn}
                          onClick={() => setShowTwixySettings(true)}
                          title="Impostazioni Twixy (Qualità, Proxy Ad-Free, Chat & Emote)"
                          aria-label="Impostazioni Twixy"
                        >
                          <Settings size={14} />
                        </button>
                      </>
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
                  </div>
                </div>
              </div>
            ) : null}
          </div>

          {!isMiniMode && isTwitchLive && showTwitchChat ? (
            <TwitchChatPanel channel={target.mediaId} onOpenSettings={() => setShowTwixySettings(true)} />
          ) : null}

          {!isMiniMode && wpState?.connected && showWpChat ? (
            <aside className={`ft-card ${styles.wpChatPanel}`} aria-label="Chat WatchParty">
              <h2>Chat WatchParty ({wpState.peers.length})</h2>
              <div className={styles.wpChatMessages}>
                {(wpState.chat_messages || []).length === 0 ? (
                  <p className={styles.sourceMeta}>Nessun messaggio ancora nella stanza.</p>
                ) : (
                  (wpState.chat_messages || []).map((m) => (
                    <div key={m.id}>
                      <strong style={{ color: m.is_leader ? 'var(--accent-fg)' : 'var(--primary-text-color)' }}>
                        {m.nick}:{' '}
                      </strong>
                      <span>{m.text}</span>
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
                >
                  <Send size={13} />
                </button>
              </form>
            </aside>
          ) : null}

          {!isMiniMode ? (
            <>
              <TwixySettingsModal open={showTwixySettings} onClose={() => setShowTwixySettings(false)} />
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

      {!isMiniMode && ((isTwitchOffline && showTwitchVodsFallback) || (target.source === 'twitch' && showTwitchVodsDrawer)) ? (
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

      {!isMiniMode ? (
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
                    <span>{ytEngagementQuery.data?.like_count_text || 'Mi piace'}</span>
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
                    {c.likes_text || (c.reply_count && c.reply_count > 0) ? (
                      <span className={styles.commentLikes}>
                        {c.likes_text ? (
                          <>
                            <ThumbsUp size={11} />
                            <span>{c.likes_text}</span>
                          </>
                        ) : null}
                        {c.reply_count && c.reply_count > 0 ? (
                          <span> · {c.reply_count} risposte</span>
                        ) : null}
                      </span>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      ) : null}

      {!isMiniMode && target.source === 'movies_tv' && scDetailQuery.data?.title?.seasons && scDetailQuery.data.title.seasons.length > 0 ? (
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

      {!isMiniMode && target.source === 'anime' && (animeEpisodesQuery.data?.episodes.length || 0) > 0 ? (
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

      {!isMiniMode && streamQuery.error ? (
        <TwixySettingsModal open={showTwixySettings} onClose={() => setShowTwixySettings(false)} />
      ) : null}
    </div>
  );
}