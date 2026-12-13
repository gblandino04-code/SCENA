export type ScenaTheme = 'dark' | 'black' | 'light';

export type PlayerExitBehavior = 'mini_player' | 'system_pip' | 'stop';

export type ScenaSource = 'youtube' | 'twitch' | 'sport' | 'anime' | 'movies_tv' | (string & {});

export type BookmarkCategory = 'tv' | 'upcoming_movie' | 'anime' | 'saved';

export interface IScenaApiError {
  ok: false;
  error_code: string;
  message: string;
  retryable: boolean;
  auth_required?: boolean;
  details?: Record<string, unknown>;
}

export interface IBackendInfo {
  ok: true;
  baseUrl: string;
  port: number;
  token: string;
  python: string;
}

export interface IStartupStatus {
  message: string;
  progress: number;
}

/* --- YouTube (FreeTube parity + OAuth sync/engagement/comments) --- */
export type YouTubeContentTab = 'videos' | 'shorts' | 'live' | 'posts';
export type YouTubeSidebarSection = 'home' | 'trending' | 'subscriptions' | 'playlists' | 'history' | 'settings';
export type YouTubeRating = 'like' | 'dislike' | 'none';

export interface IYouTubeVideo {
  source: 'youtube';
  id: string;
  title: string;
  author: string;
  author_id: string;
  thumbnail_url: string;
  duration_sec: number;
  duration_text: string;
  views_text: string;
  published_text: string;
  is_live: boolean;
  is_short?: boolean;
  watched_at?: number;
  progress_sec?: number;
}

export interface IYouTubeChannelSummary {
  id: string;
  name: string;
  handle?: string;
  avatar_url?: string;
  banner_url?: string;
  subscribers_text?: string;
  video_count_text?: string;
  description?: string;
  added_at?: number;
}

export interface IYouTubePost {
  id: string;
  author: string;
  author_id: string;
  avatar_url: string;
  text: string;
  published_text: string;
  likes_text: string;
  image_url: string;
}

export interface IYouTubeComment {
  id: string;
  author: string;
  author_id: string;
  avatar_url: string;
  text: string;
  published_text: string;
  likes_text: string;
  reply_count?: number;
  is_pinned?: boolean;
  is_liked?: boolean;
  replies_continuation?: string;
  reply_params?: string;
  like_action?: string;
  unlike_action?: string;
  delete_action?: string;
  can_delete?: boolean;
  is_own?: boolean;
}

export interface IYouTubeCommentsResponse {
  ok: true;
  video_id: string;
  total_text?: string;
  comments: IYouTubeComment[];
}

export interface IYouTubeCommentRepliesResponse {
  ok: true;
  video_id: string;
  comment_id: string;
  replies: IYouTubeComment[];
  continuation?: string;
}

export interface IYouTubeDownloadQuality {
  label: string;
  height: number;
  url: string;
  mime_type: string;
  content_length?: number;
  requires_ffmpeg: boolean;
}

export interface IYouTubeDownloadOptionsResponse {
  ok: true;
  video_id: string;
  title: string;
  author: string;
  duration_sec: number;
  has_ffmpeg?: boolean;
  progressive: IYouTubeDownloadQuality[];
  adaptive_video: IYouTubeDownloadQuality[];
  video_qualities: IYouTubeDownloadQuality[];
  best_audio_url: string;
  best_audio_ext: string;
}

export interface IYouTubeDownloadProgress {
  downloadId: string;
  videoId: string;
  format: 'mp4' | 'mp3';
  status: 'downloading' | 'converting' | 'completed' | 'canceled' | 'error';
  progress: number;
  message: string;
  filePath?: string;
  fileName?: string;
}

export interface IYouTubeVideoEngagement {
  ok: true;
  video_id: string;
  authenticated: boolean;
  like_count_text: string;
  rating: YouTubeRating;
}

export interface IYouTubePlaylist {
  id: string;
  name: string;
  videos: IYouTubeVideo[];
  created_at: number;
}

export interface IYouTubeFreeTubeSettings {
  region: string;
  lang: string;
  defaultQuality: string;
  autoplay: boolean;
  rememberHistory: boolean;
  hideShorts: boolean;
  hideLive: boolean;
  hidePosts: boolean;
  useEmbedFallback: boolean;
}

export interface IYouTubeAuthStatus {
  ok: true;
  authenticated: boolean;
  has_saved_credentials?: boolean;
  auth_mode?: 'oauth' | 'cookie' | 'none';
  credential_state?: 'valid' | 'expired' | 'not_connected';
  last_error?: string;
  account_name: string;
  account_handle: string;
  account_avatar: string;
}

export interface IYouTubeConnectionTestResult {
  ok: true;
  valid: boolean;
  auth_mode: 'oauth' | 'cookie' | 'none';
  error_code: string;
  account_name?: string;
  account_handle?: string;
  message: string;
}

export interface IYouTubeDeviceAuthStart {
  ok: true;
  user_code: string;
  verification_url: string;
  expires_in: number;
  interval: number;
}

export interface IYouTubeDeviceAuthPoll {
  ok: true;
  status: 'pending' | 'authorized' | 'expired' | 'error' | 'idle';
  interval?: number;
  authenticated?: boolean;
  account_name?: string;
  account_handle?: string;
  account_avatar?: string;
  message?: string;
}

export interface IYouTubeStoreState {
  ok: true;
  subscriptions: IYouTubeChannelSummary[];
  account_subscriptions?: IYouTubeChannelSummary[];
  playlists: IYouTubePlaylist[];
  history: IYouTubeVideo[];
  settings: IYouTubeFreeTubeSettings;
  auth?: {
    authenticated: boolean;
    account_name: string;
    account_handle: string;
    account_avatar: string;
  };
}

export interface IYouTubeStream {
  ok: true;
  source: 'youtube';
  video_id: string;
  title: string;
  author: string;
  channel_id: string;
  description: string;
  duration_sec: number;
  view_count: number;
  is_live: boolean;
  thumbnail_url: string;
  stream_type: 'hls' | 'mp4' | 'split' | 'embed';
  fallback_reason?: string;
  age_restricted?: boolean;
  requires_auth?: boolean;
  playback_url: string;
  embed_url?: string;
  audio_url?: string;
  qualities: Array<{ label: string; url: string; mime_type: string }>;
}

/* --- Twitch --- */
export interface ITwitchAuthUser {
  id: string;
  login: string;
  display_name: string;
  avatar_url: string;
}

export interface ITwitchAuthStatus {
  ok: true;
  authenticated: boolean;
  user: ITwitchAuthUser | null;
}

export interface ITwitchDeviceStart {
  ok: true;
  device_code: string;
  user_code: string;
  verification_uri: string;
  expires_in: number;
  interval: number;
}

export interface ITwitchCategory {
  id: string;
  name: string;
  display_name: string;
  box_art_url: string;
  viewers: number;
}

export interface ITwitchStreamCard {
  source: 'twitch';
  login: string;
  display_name: string;
  title: string;
  game: string;
  viewers: number;
  is_live: boolean;
  has_vods: boolean;
  avatar_url: string;
  thumbnail_url: string;
  tags: string[];
}

export interface ITwitchVod {
  id: string;
  channel: string;
  display_name: string;
  title: string;
  duration: number;
  views: number;
  created_at: string;
  game: string;
  thumbnail_url: string;
  avatar_url: string;
  sub_only: boolean;
}

export interface ITwitchClipResult {
  ok: true;
  mode?: 'local' | 'twitch' | string;
  channel: string;
  display_name: string;
  slug: string;
  clip_url: string;
  edit_url: string;
  file_path?: string;
  file_name?: string;
  folder_path?: string;
  duration_sec?: number;
  buffered_sec?: number;
  size_bytes?: number;
  used_ffmpeg?: boolean;
  title: string;
}

export interface ITwitchClipBufferStatus {
  ok: true;
  channel: string;
  buffered_sec: number;
  segments_count: number;
  has_ffmpeg: boolean;
  clips_dir: string;
}

export interface ITwitchStreamPlayback {
  ok: true;
  source: 'twitch';
  channel: string;
  vod_id?: string;
  display_name?: string;
  title?: string;
  game?: string;
  viewers?: number;
  avatar_url?: string;
  tags?: string[];
  is_verified?: boolean;
  started_at?: string;
  stream_type: 'hls';
  is_live: boolean;
  quality: string;
  qualities: string[];
  mode_label?: string;
  playback_url: string;
  backup_playback_url?: string;
}

export interface ITwitchAdblockDiagnostics {
  ok: true;
  enabled: boolean;
  status: 'active' | 'disabled' | 'error';
  port: number;
  ads_blocked_count: number;
  active_channel: string;
  is_cloudfront_fallback: boolean;
  last_error: string;
  logs: string[];
}

export interface ITwixySettings {
  stream_mode: 'proxy_first' | 'direct_embed' | 'xtra_direct';
  default_quality: string;
  ad_stripper_enabled: boolean;
  turbo_level: 0 | 1 | 2;
  player_engine: 'hls' | 'mpv';
  chat_show_timestamps: boolean;
  chat_show_badges: boolean;
  chat_enable_third_party_emotes: boolean;
  chat_font_size: number;
}

export interface ITwitchChannelReward {
  id: string;
  title: string;
  prompt: string;
  cost: number;
  background_color: string;
  is_paused: boolean;
  is_in_stock: boolean;
  is_user_input_required: boolean;
  image_url: string;
}

export interface ITwitchChannelPoints {
  ok: true;
  authenticated: boolean;
  channel: string;
  channel_id: string;
  balance: number;
  points_name: string;
  claim_id: string;
  rewards: ITwitchChannelReward[];
}

export interface ITwitchChatSegment {
  type: 'text' | 'emote';
  text: string;
  url?: string;
  source?: string;
}

export interface ITwitchChatBadge {
  id: string;
  version: string;
  url: string;
  title: string;
}

export interface ITwitchChatMessage {
  id: string;
  user: string;
  login: string;
  color: string;
  text: string;
  segments: ITwitchChatSegment[];
  badges: ITwitchChatBadge[];
  is_action: boolean;
  is_first_msg: boolean;
  is_mod: boolean;
  is_sub: boolean;
  reply_to_user?: string;
  reply_to_text?: string;
  ts: number;
  is_system: boolean;
  is_self?: boolean;
}

export type ITwitchChatSseFrame =
  | {
    type: 'init';
    status?: { channel: string; connected: boolean; authenticated: boolean; username: string };
    history?: ITwitchChatMessage[];
  }
  | {
    type: 'status';
    data: { channel: string; connected: boolean; authenticated: boolean; username: string };
  }
  | {
    type: 'message';
    data: ITwitchChatMessage;
  };

export interface ITwitchEmoteItem {
  name: string;
  url: string;
  source: string;
}

export interface ITwitchEmoteCatalog {
  ok: true;
  channel: string;
  channel_emotes: ITwitchEmoteItem[];
  global_emotes: ITwitchEmoteItem[];
  emojis: string[];
}

export interface ITwitchHypeTrain {
  id: string;
  kind: 'normal' | 'treasure' | 'golden';
  level: number;
  progression: number;
  goal: number;
  total: number;
  pct: number;
  remaining_seconds: number;
  expires_at?: string;
  all_time_high_level: number;
  conductor: { name: string; avatar_url: string; source: string } | null;
  reward_emote_urls: string[];
}

export interface ITwitchPinnedMessage {
  id: string;
  type: string;
  sender_name: string;
  sender_color: string;
  pinned_by: string;
  text: string;
  fragments: Array<{ text: string; emote_url?: string }>;
}

export interface ITwitchPoll {
  id: string;
  title: string;
  status: string;
  total_voters: number;
  remaining_seconds: number;
  choices: Array<{ id: string; title: string; votes: number; pct: number }>;
}

export interface ITwitchPrediction {
  id: string;
  title: string;
  status: string;
  winning_outcome_id: string;
  total_points: number;
  outcomes: Array<{ id: string; title: string; color: string; users: number; points: number; pct: number }>;
}

export interface ITwitchLiveExtras {
  ok: true;
  channel: string;
  hype_train: ITwitchHypeTrain | null;
  pinned_messages: ITwitchPinnedMessage[];
  active_poll: ITwitchPoll | null;
  active_prediction: ITwitchPrediction | null;
}

/* --- Sport --- */
export interface ISportCategory {
  sport_type: number;
  name: string;
}

export interface ISportMatch {
  source: 'sport';
  match_id: number;
  sport_type: number;
  sport_name: string;
  league_name: string;
  league_logo: string;
  country_name: string;
  country_flag?: string;
  event_title: string;
  home_name: string;
  home_logo: string;
  home_flag?: string;
  home_score: number | string | null;
  away_name: string;
  away_logo: string;
  away_flag?: string;
  away_score: number | string | null;
  is_live: boolean;
  is_finished: boolean;
  minute_str: string;
  time_str: string;
  date_str: string;
  match_date_ms: number;
  has_stream: boolean;
  streams_count: number;
  hot: boolean;
  is_italian?: boolean;
}

export interface ISportCacheStatus {
  ok: true;
  logos_lookup_bytes: number;
  logos_lookup_entries: number;
  logos_http_bytes: number;
  logos_http_files: number;
  logos_total_bytes: number;
  data_bytes: number;
  data_matches: number;
  updated_at: number;
  live_updated_at: number;
}

export interface ISportMatchDetails {
  ok: true;
  match: ISportMatch | null;
  streams_count: number;
  events: Array<Record<string, unknown>>;
  stats: Array<Record<string, unknown>>;
  lineups: Record<string, unknown>;
}

export interface ISportStreamPlayback {
  ok: true;
  source: 'sport';
  match: ISportMatch;
  stream_type: 'hls' | 'mp4';
  playback_url: string;
  stream_index: number;
  available_streams: Array<{ index: number; label: string; stream_id: number }>;
}

/* --- Anime --- */
export interface IAnimeItem {
  source: 'anime';
  id: string;
  slug: string;
  title: string;
  title_orig: string;
  synopsis: string;
  cover_url: string;
  episode_count: number;
  status: string;
  status_raw?: string;
  format?: string;
  season?: string;
  score?: number | string | null;
  duration?: number | string | null;
  genres?: string[];
  studios?: string[];
  languages: string[];
  year?: number | string | null;
}

export interface IAnimeFilterFacet {
  id: string;
  slug: string;
  name: string;
  label: string;
  count: number;
}

export interface IAnimeFiltersResponse {
  ok: true;
  total_anime: number;
  genres: IAnimeFilterFacet[];
  studios: IAnimeFilterFacet[];
  years: number[];
  types: string[];
}

export interface IAnimeCalendarEntry {
  day: string;
  date_iso?: string;
  air_time: string;
  next_episode: number;
  language?: string;
  hiatus_note?: string;
  anime: IAnimeItem;
}

export interface IAnimeCalendarDay {
  day: string;
  day_short?: string;
  day_num?: number;
  month_short?: string;
  date_iso?: string;
  is_today?: boolean;
  items: IAnimeCalendarEntry[];
}

export interface IAnimeCalendarResponse {
  ok: true;
  week_offset?: number;
  week_start?: string;
  week_end?: string;
  week_label?: string;
  source?: string;
  today?: string;
  days: IAnimeCalendarDay[];
}

export interface IAnimeNextAiring {
  episode: number;
  airing_at: string;
  airing_ts: number;
  date_iso: string;
  date_it: string;
  air_time: string;
  is_today: boolean;
  hiatus_note?: string;
}

export interface IAnimeDetail extends IAnimeItem {
  banner_url: string;
  genres: string[];
  studios: string[];
  score?: number | string | null;
  format: string;
  season: string;
  duration?: number | string | null;
  trailer_url: string;
  alt_titles: string[];
  next_airing?: IAnimeNextAiring | null;
}

export interface IAnimeRelation {
  label: string;
  anime: IAnimeItem;
}

export interface IAnimeLatestEpisode {
  source: 'anime';
  episode_id: string;
  episode_number: number;
  language: string;
  languages: string[];
  created_at: string;
  anime: IAnimeItem;
}

export interface IAnimeEpisode {
  id: string;
  number: number;
  title: string;
  is_filler: boolean;
  air_date: string;
}

export interface IAnimeStreamPlayback {
  ok: true;
  source: 'anime';
  slug: string;
  title: string;
  episode_number: number;
  episode_title: string;
  stream_type: 'mp4' | 'hls';
  playback_url: string;
  language: string;
  quality: string;
  available_streams: Array<{ url: string; language: string; quality: string; server: string }>;
}

/* --- Film & Serie TV (StreamingCommunity) --- */
export interface IMovieTvTitle {
  source: 'movies_tv';
  id: number;
  slug: string;
  name: string;
  type: 'movie' | 'tv' | string;
  score?: number | string | null;
  sub_ita: boolean;
  seasons_count: number;
  last_air_date: string;
  release_date?: string;
  genres?: string[];
  poster_url: string;
  cover_url?: string;
  backdrop_url: string;
  logo_url?: string;
  views?: number;
  runtime?: number;
  age?: number | string | null;
}

export interface IMovieTvFilterOption {
  id: string;
  name: string;
}

export interface IMovieTvFiltersResponse {
  ok: true;
  domain: string;
  types: IMovieTvFilterOption[];
  genres: IMovieTvFilterOption[];
  countries: string[];
  years: string[];
  scores: number[];
  services: IMovieTvFilterOption[];
}

export interface IMovieTvArchiveResponse {
  ok: true;
  domain: string;
  page: number;
  offset: number;
  limit: number;
  total: number;
  has_more: boolean;
  titles: IMovieTvTitle[];
}

export interface IMovieTvSlider {
  name: string;
  label: string;
  titles: IMovieTvTitle[];
}

export interface IMovieTvSeason {
  id: number;
  number: number;
  name: string;
  episodes_count: number;
}

export interface IMovieTvEpisode {
  id: number;
  number: number;
  name: string;
  plot: string;
  duration?: number | null;
  thumbnail_url: string;
}

export interface IMovieTvTrailer {
  youtube_id: string;
  name?: string;
}

export interface IMovieTvTitleDetail extends IMovieTvTitle {
  plot: string;
  status: string;
  quality: string;
  original_name?: string;
  cast?: string[];
  directors?: string[];
  countries?: string[];
  trailers?: IMovieTvTrailer[];
  related?: IMovieTvTitle[];
  seasons: IMovieTvSeason[];
  current_season: number;
  episodes: IMovieTvEpisode[];
}

export interface IMovieTvStreamPlayback {
  ok: true;
  source: 'movies_tv';
  title_id: number;
  episode_id: number | null;
  stream_type: 'hls';
  playback_url: string;
  can_play_fhd: boolean;
}

/* --- Bookmarks --- */
export interface IBookmarkEpisodeProgress {
  progress_sec: number;
  duration_sec: number;
  completed?: boolean;
  updated_at?: number;
}

export interface IBookmarkCurrentEpisode {
  season: number;
  episode: number;
  episode_id?: number | null;
}

export interface IBookmarkItem {
  id: string;
  source: ScenaSource;
  media_id: string;
  slug: string;
  title: string;
  category: BookmarkCategory;
  aspect: '16:9' | '2:3';
  cover_url: string;
  progress_label: string;
  progress_sec: number;
  duration_sec: number;
  known_episodes: number;
  watched_episodes?: number;
  unseen_episodes?: number;
  known_seasons: number;
  tracked_season?: number;
  seasons_info?: Array<{ number: number; episodes_count: number }>;
  watched_by_season?: Record<string, number>;
  watched_state?: 'in_progress' | 'watched';
  completed_at?: number | null;
  episode_progress?: Record<string, IBookmarkEpisodeProgress>;
  current_episode?: IBookmarkCurrentEpisode | null;
  track_releases?: boolean;
  is_upcoming: boolean;
  series_status?: 'ongoing' | 'completed' | 'upcoming' | 'unknown' | string;
  is_ongoing?: boolean;
  has_new_release: boolean;
  notify_new_release?: boolean;
  release_badge: string;
  pinned?: boolean;
  pin_order?: number;
  twitch_user_id?: string;
  twitch_login?: string;
  twitch_avatar_url?: string;
  twitch_display_name?: string;
  twitch_is_live?: boolean;
  twitch_viewers?: number;
  twitch_stream_title?: string;
  twitch_category?: string;
  twitch_started_at?: string;
  twitch_status_pending?: boolean;
  twitch_status_stale?: boolean;
  extra: Record<string, unknown>;
  created_at: number;
  updated_at: number;
}

export interface IBookmarksResponse {
  ok: true;
  items: IBookmarkItem[];
  new_releases_count: number;
  notify_releases_count?: number;
  watched_count?: number;
  in_progress_count?: number;
  last_check_ts: number;
  checking: boolean;
  twitch_last_error?: string;
}

/* --- WatchParty --- */
export interface IWatchPartyPeer {
  nick: string;
  is_leader: boolean;
  last_seen: number;
}

export interface IWatchPartyMedia {
  source?: ScenaSource | '';
  media_id?: string;
  title?: string;
  pos_ms?: number;
  paused?: boolean;
  extra?: Record<string, unknown>;
  module_version?: string;
  watchparty_protocol?: number;
}

export interface IWatchPartyChatMessage {
  id: string;
  sender_id: string;
  nick: string;
  is_leader: boolean;
  text: string;
  ts: number;
  is_self?: boolean;
}

export interface IWatchPartyState {
  ok: true;
  status: 'disconnected' | 'connecting' | 'connected' | 'reconnecting' | string;
  connected: boolean;
  is_leader: boolean;
  room_code: string;
  invite_token: string;
  short_code?: string;
  short_code_expires_at?: number;
  room_mode?: 'open' | 'private';
  pending_knocks?: Array<{ id: string; nick: string; ts: number }>;
  topic: string;
  broker: string;
  transport: string;
  peers: IWatchPartyPeer[];
  current_media: IWatchPartyMedia;
  chat_messages?: IWatchPartyChatMessage[];
  clock_offset_sec: number;
  clock_skew_warning?: boolean;
  leader_disconnected?: boolean;
  watchparty_protocol?: number;
  last_error: string;
}

export interface IWatchPartySseMessage {
  event: {
    event: string;
    sender_id?: string;
    nick?: string;
    packet?: Record<string, unknown>;
    error?: string;
  };
  state: IWatchPartyState;
}

/* --- Global Cast --- */
export interface ICastDevice {
  id: string;
  name: string;
  model: string;
  kind: 'chromecast' | 'dlna' | 'firestick' | string;
  ip: string;
  port: number;
  control_url?: string;
  adb_ready?: boolean;
  kodi_ready?: boolean;
  video_capable?: boolean;
  manual?: boolean;
  unreachable?: boolean;
  rendering_control_url?: string;
  location?: string;
  udn?: string;
}

export type CastProviderId = 'chromecast' | 'firestick' | 'dlna';

export interface ICastCapabilities {
  supportsPlay: boolean;
  supportsPause: boolean;
  supportsSeek: boolean;
  supportsVolume: boolean;
  supportsMute: boolean;
  supportsStop: boolean;
  supportsState: boolean;
}

export interface ICastProviderInfo {
  id: CastProviderId;
  name: string;
  subtitle: string;
  enabled: boolean;
  capabilities: ICastCapabilities;
}

export interface ICastProvidersResponse {
  ok: true;
  providers: ICastProviderInfo[];
  quick: CastProviderId[];
  selected: CastProviderId | '';
  default: string;
  last: string;
  manual_dlna: ICastDevice[];
}

export interface ICastState {
  status: 'idle' | 'loading' | 'playing' | 'paused' | 'error';
  message: string;
  position_sec?: number | null;
  duration_sec?: number | null;
  volume?: number | null;
  mode?: string;
  mime?: string;
  muted?: boolean;
}

export interface ICastMediaPayload {
  media_id?: string;
  source: ScenaSource;
  title: string;
  stream_type: 'hls' | 'mp4' | 'split' | 'embed';
  fallback_reason?: string;
  playback_url: string;
  audio_url?: string;
  embed_url?: string;
  is_live?: boolean;
}

export interface ICastSession {
  active: boolean;
  kind: 'chromecast' | 'dlna' | 'firestick' | string;
  mode: string;
  device_name: string;
  ip: string;
  port: number;
  player_label: string;
  title: string;
  source: string;
  stream_url: string;
  player_page_url: string;
  provider?: CastProviderId;
  capabilities?: ICastCapabilities;
  device_id?: string;
  control_url?: string;
  rendering_control_url?: string;
  location?: string;
  udn?: string;
  started_at?: number;
}

export interface ICastPreparedUrls {
  ok: true;
  sid: string;
  lan_ip: string;
  relay_port: number;
  stream_url: string;
  player_page_url: string;
  stream_type: string;
}

/* --- Cronologia visualizzazioni per app --- */
export interface IWatchHistoryItem {
  id: string;
  source: ScenaSource;
  kind: 'live' | 'vod' | 'episode' | 'movie' | 'video' | string;
  media_id: string;
  title: string;
  subtitle: string;
  cover_url: string;
  slug?: string;
  media_type?: string;
  season_number?: number | null;
  episode_id?: number | null;
  episode_number?: number | null;
  lang?: string;
  vod_id?: string;
  channel?: string;
  progress_sec: number;
  duration_sec: number;
  watched_at: number;
  extra?: Record<string, unknown>;
}

export interface IWatchHistoryResponse {
  ok: true;
  items: IWatchHistoryItem[];
  counts: Record<string, number>;
  sizes_bytes?: Record<string, number>;
  history_enabled: Record<string, boolean>;
}

/* --- Settings --- */
export interface IAccountSyncStatus {
  ok: true;
  configured: boolean;
  guest_mode: boolean;
  authenticated: boolean;
  email: string;
  user_id: string;
  device_label: string;
  token_storage: string;
  pending_outbox_count: number;
  last_sync_ts: number;
  last_error: string;
  paused_project: boolean;
  has_local_backup: boolean;
  syncing: boolean;
  confirmation_required?: boolean;
  deleted?: boolean;
  message?: string;
}

export interface ISettingSchemaMeta {
  default: unknown;
  section: string;
  scope: 'device' | 'user_pref';
  tipo: 'A' | 'B';
  platform: 'all' | 'desktop' | 'android';
}

export interface ISettingsData {
  config_schema_version?: number;
  theme: ScenaTheme;
  player_exit_behavior?: PlayerExitBehavior;
  download_dir?: string;
  streaming_community_domain: string;
  streaming_community_override: string;
  streaming_community_domain_checked_at: number;
  watch_party_nickname: string;
  watch_party_custom_broker?: {
    host: string;
    port: number;
    username: string;
    has_password?: boolean;
    password?: string;
    clear_password?: boolean;
  };
  watch_party_link_base_url?: string;
  store_catalog_url?: string;
  store_channel?: 'stable' | 'beta';
  bookmarks_check_interval_min: number;
  bookmarks_twitch_v2?: boolean;
  bookmarks_twitch_refresh_sec?: 30 | 60 | 300 | 0;
  bookmarks_twitch_live_on_top?: boolean;
  bookmarks_twitch_show_stale_badge?: boolean;
  sport_default_filter?: 'all' | 'italy';
  sport_auto_refresh?: boolean;
  sport_live_refresh_sec?: 15 | 30 | 60;
  sport_prewarm_on_startup?: boolean;
  cast_provider_chromecast_enabled?: boolean;
  cast_provider_firestick_enabled?: boolean;
  cast_provider_dlna_enabled?: boolean;
  cast_quick_providers?: string[];
  cast_default_provider?: 'last' | CastProviderId;
  cast_network_iface?: 'auto' | 'wifi' | 'hotspot';
  cast_dlna_port?: number;
  cast_dlna_flow_mode?: 'auto' | 'direct' | 'proxy' | 'ts';
  cast_dlna_start_timeout_sec?: number;
  cast_search_timeout_sec?: number;
  cast_dlna_unicast_search?: boolean;
  twitch_video_fit?: 'fit' | 'fill';
  twitch_playback_profile?: 'low_latency' | 'stable_anti_ad';
  twitch_auto_speed_catchup?: boolean;
  twitch_max_catchup_speed?: number;
  twitch_default_quality?: '' | 'source' | '1080p' | '720p' | '480p' | string;
  twitch_ad_stripper_enabled?: boolean;
  twitch_show_adblock_logs?: boolean;
  twitch_mpv_cache_secs?: number;
  twitch_mpv_demuxer_max_mb?: number;
  twitch_overlay_controls_mode?: boolean;
  twitch_controls_hide_delay_ms?: 1000 | 2500 | 5000 | 0;
  twitch_hide_cursor_on_idle?: boolean;
  twitch_chat_show_timestamps?: boolean;
  twitch_chat_show_badges?: boolean;
  twitch_chat_enable_third_party_emotes?: boolean;
  twitch_chat_font_size?: number;
  youtube_android_auth_method?: 'device_flow' | 'cookie_manual';
  youtube_diagnostic_logs_enabled?: boolean;
  supabase_url?: string;
  supabase_anon_key?: string;
  sync_auto_enabled?: boolean;
  sync_manga_progress?: boolean;
  sync_watch_history?: boolean;
  sync_wifi_only?: boolean;
  sync_poll_interval_sec?: number;
  manga_enabled_sites?: Record<string, boolean>;
  manga_custom_sites?: Array<Record<string, unknown>>;
  manga_read_scroll_ratio?: number;
  manga_read_dwell_sec?: number;
  manga_history_delay_sec?: number;
  manga_auto_track_saved?: boolean;
  manga_adblock_enabled?: boolean;
  manga_metadata_providers?: string[];
  manga_notify_new_chapters?: boolean;
  manga_notify_interval_min?: number;
  manga_default_check_mode?: 'auto' | 'it' | 'en' | 'all';
  manga_check_on_startup?: boolean;
  manga_count_decimal_chapters?: boolean;
  notify_enabled?: boolean;
  notify_on_app_open?: boolean;
  notify_keep_background?: boolean;
  notify_sound?: boolean;
  notify_group_mode?: 'grouped' | 'individual';
  notify_max_series?: number;
  notify_show_counts?: boolean;
  notify_types?: 'all' | 'anime' | 'tv';
  notify_selected_ids?: string[];
  history_enabled?: Record<string, boolean>;
}

/* --- Store & Moduli --- */
export interface IInstalledModule {
  id: string;
  name: string;
  description: string;
  icon: string;
  category: string;
  version: string;
  min_core: string;
  watchparty_protocol: number;
  ui_page: 'generic' | 'youtube' | 'twitch' | 'sport' | 'anime' | 'movies_tv' | string;
  permissions: string[];
  dependencies: string[];
  changelog: string;
  installed: true;
  size?: number;
  previous_versions: string[];
  load_error?: string;
}

export interface ICatalogAppCard {
  id: string;
  name: string;
  description: string;
  icon: string;
  category: string;
  version: string;
  installed_version?: string;
  min_core: string;
  core_compatible: boolean;
  core_requirement_message: string;
  size: number;
  changelog: string;
  channel: string;
  is_new: boolean;
}

export interface IStoreOverview {
  ok: true;
  core_version: string;
  watchparty_protocol: number;
  offline: boolean;
  catalog_error: string;
  checked_at: number;
  installed: IInstalledModule[];
  total_installed_size?: number;
  updates: ICatalogAppCard[];
  discover: ICatalogAppCard[];
  badge_count: number;
  updates_count: number;
  unread_new_count: number;
}

export interface ISourceHealth {
  ok: boolean;
  engine: string;
  error?: string;
}

export interface ISettingsResponse {
  ok: true;
  settings: ISettingsData;
  schema?: Record<string, ISettingSchemaMeta>;
  sources?: Record<string, ISourceHealth>;
}

/* --- Skip Segments (Intro Skip & SponsorBlock) --- */
export interface ISkipSegment {
  id: string;
  category: 'sponsor' | 'selfpromo' | 'interaction' | 'intro' | 'outro' | 'recap' | 'preview' | 'music_offtopic' | string;
  label: string;
  color: string;
  start: number;
  end: number;
  verified: boolean;
  provider: string;
}

export interface ISkipSegmentsResponse {
  ok: true;
  provider: string;
  segments: ISkipSegment[];
}

/* --- Player target --- */
export interface IPlayerTarget {
  source: ScenaSource;
  mediaId: string;
  title: string;
  subtitle?: string;
  coverUrl?: string;
  slug?: string;
  mediaType?: string;
  seasonNumber?: number;
  episodeId?: number;
  episodeNumber?: number;
  lang?: string;
  sportType?: number;
  sportStreamIndex?: number;
  vodId?: string;
  startPosSec?: number;
  startPaused?: boolean;
}

export interface ICoreUpdateStatus {
  status: 'idle' | 'checking' | 'available' | 'downloading' | 'downloaded' | 'not-available' | 'error' | 'dev' | string;
  currentVersion: string;
  availableVersion: string;
  progress: number;
  message: string;
  releaseNotes?: string;
  releaseName?: string;
  releaseDate?: string;
  downloadUrl?: string;
  assetName?: string;
  assetSize?: number;
}

/* --- Electron preload bridge --- */
export interface IScenaElectronBridge {
  getBackendInfo: () => Promise<IBackendInfo | IScenaApiError>;
  onStartupStatus: (cb: (payload: IStartupStatus) => void) => () => void;
  onNavCommand?: (cb: (cmd: 'back' | 'forward') => void) => () => void;
  youtube: {
    getRecommendedHome?: (tab?: YouTubeContentTab, continuation?: string) => Promise<{ ok: true; tab?: string; region?: string; videos: IYouTubeVideo[]; posts?: IYouTubePost[]; continuation?: string; has_more?: boolean; feed_state?: 'ok' | 'empty' } | IScenaApiError>;
    getHome: (tab?: YouTubeContentTab) => Promise<{ ok: true; tab?: string; videos: IYouTubeVideo[]; posts?: IYouTubePost[] } | IScenaApiError>;
    search: (query: string, tab?: YouTubeContentTab | 'channels') => Promise<{ ok: true; query: string; tab?: string; videos: IYouTubeVideo[]; channels?: IYouTubeChannelSummary[]; posts?: IYouTubePost[] } | IScenaApiError>;
    getChannel: (channelId: string, tab?: YouTubeContentTab) => Promise<{ ok: true; tab: string; channel: IYouTubeChannelSummary; videos: IYouTubeVideo[]; posts: IYouTubePost[] } | IScenaApiError>;
    getSubscriptionsFeed: (tab?: YouTubeContentTab, force?: boolean) => Promise<{ ok: true; tab: string; subscriptions_count: number; videos: IYouTubeVideo[]; posts: IYouTubePost[] } | IScenaApiError>;
    getState: () => Promise<IYouTubeStoreState | IScenaApiError>;
    getAuthStatus?: () => Promise<IYouTubeAuthStatus | IScenaApiError>;
    startDeviceAuth?: () => Promise<IYouTubeDeviceAuthStart | IScenaApiError>;
    pollDeviceAuth?: () => Promise<IYouTubeDeviceAuthPoll | IScenaApiError>;
    loginWithToken?: (rawToken: string) => Promise<IYouTubeAuthStatus | IScenaApiError>;
    logoutAuth?: () => Promise<IYouTubeAuthStatus | IScenaApiError>;
    testConnection?: () => Promise<IYouTubeConnectionTestResult | IScenaApiError>;
    getDiagnostics?: () => Promise<{ ok: true; logs: string[] } | IScenaApiError>;
    clearDiagnostics?: () => Promise<{ ok: true; logs: string[] } | IScenaApiError>;
    syncAccountSubscriptions?: () => Promise<{ ok: true; synced: number; subscriptions: IYouTubeChannelSummary[] } | IScenaApiError>;
    getVideoEngagement?: (videoId: string) => Promise<IYouTubeVideoEngagement | IScenaApiError>;
    rateVideo?: (videoId: string, rating: YouTubeRating) => Promise<{ ok: true; video_id: string; rating: YouTubeRating } | IScenaApiError>;
    getVideoComments?: (videoId: string) => Promise<IYouTubeCommentsResponse | IScenaApiError>;
    postVideoComment?: (videoId: string, text: string) => Promise<{ ok: true; comment: IYouTubeComment } | IScenaApiError>;
    getCommentReplies?: (videoId: string, commentId: string, continuation?: string) => Promise<IYouTubeCommentRepliesResponse | IScenaApiError>;
    replyToComment?: (videoId: string, commentId: string, replyParams: string, text: string) => Promise<{ ok: true; reply: IYouTubeComment } | IScenaApiError>;
    likeComment?: (videoId: string, commentId: string, likeAction: string, liked: boolean) => Promise<{ ok: true; comment_id: string; liked: boolean } | IScenaApiError>;
    deleteComment?: (videoId: string, commentId: string, deleteAction?: string, parentCommentId?: string) => Promise<{ ok: true; comment_id: string; local_only?: boolean } | IScenaApiError>;
    getDownloadOptions?: (videoId: string) => Promise<IYouTubeDownloadOptionsResponse | IScenaApiError>;
    startDownload?: (opts: { videoId: string; title?: string; format: 'mp4' | 'mp3'; quality?: string; askPath?: boolean }) => Promise<{ ok: true; downloadId: string; filePath: string; fileName: string; format: 'mp4' | 'mp3'; usedFfmpeg: boolean } | { ok: false; canceled?: boolean; error_code?: string; message?: string }>;
    cancelDownload?: (downloadId: string) => Promise<{ ok: boolean }>;
    onDownloadProgress?: (cb: (payload: IYouTubeDownloadProgress) => void) => () => void;
    reportPlayback?: (videoId: string, posSec?: number) => Promise<{ ok: true; reported: boolean } | IScenaApiError>;
    openPipWindow?: (opts: { embedUrl: string; title?: string; videoId?: string; startTime?: number; startPaused?: boolean }) => Promise<{ ok: boolean; message?: string }>;
    closePipWindow?: (opts?: { silent?: boolean }) => Promise<{ ok: boolean }>;
    onPipClosed?: (cb: (payload: { time: number; paused?: boolean; restore?: boolean; native?: boolean }) => void) => () => void;
    toggleSubscription: (channel: IYouTubeChannelSummary) => Promise<{ ok: true; subscribed: boolean; subscriptions: IYouTubeChannelSummary[] } | IScenaApiError>;
    createPlaylist: (name: string) => Promise<{ ok: true; playlist: IYouTubePlaylist; playlists: IYouTubePlaylist[] } | IScenaApiError>;
    deletePlaylist: (id: string) => Promise<{ ok: true; playlists: IYouTubePlaylist[] } | IScenaApiError>;
    togglePlaylistVideo: (playlistId: string, video: IYouTubeVideo) => Promise<{ ok: true; added: boolean; playlists: IYouTubePlaylist[] } | IScenaApiError>;
    clearHistory: (videoId?: string) => Promise<{ ok: true; history: IYouTubeVideo[] } | IScenaApiError>;
    updateSettings: (patch: Partial<IYouTubeFreeTubeSettings>) => Promise<{ ok: true; settings: IYouTubeFreeTubeSettings } | IScenaApiError>;
    importFromFreeTube: () => Promise<(IYouTubeStoreState & { imported: { subscriptions: number; playlists: number; history: number } }) | IScenaApiError>;
    getStream: (videoId: string) => Promise<IYouTubeStream | IScenaApiError>;
  };
  copyText: (text: string) => Promise<boolean>;
  openExternal?: (url: string) => Promise<boolean>;
  showItemInFolder?: (filePath: string) => Promise<boolean>;
  openPath?: (filePath: string) => Promise<boolean>;
  setNativeTheme: (theme: ScenaTheme) => Promise<boolean>;
  notifyRendererReady?: () => Promise<boolean>;
  getNativeWindowHandle?: () => Promise<{ ok: boolean; hwnd: number; dpr: number }>;
  setWindowFullscreen?: (fs: boolean) => Promise<boolean>;
  syncMpvOverlay?: (state: {
    active: boolean;
    visible?: boolean;
    hideCursor?: boolean;
    bounds?: { left: number; top: number; bottom: number; width: number; height: number };
    paused?: boolean;
    muted?: boolean;
    volume?: number;
    channel?: string;
    title?: string;
    quality?: string;
    qualities?: string[];
    videoFit?: 'fit' | 'fill';
    chatOpen?: boolean;
  }) => Promise<{ ok: boolean; shown?: boolean; visible?: boolean }>;
  onMpvOverlayCommand?: (cb: (cmd: { type: string; value?: unknown; hovering?: boolean }) => void) => () => void;
  consumeDeepLink?: () => Promise<string | null>;
  onDeepLink?: (cb: (url: string) => void) => () => void;
  reloadElectronModules?: () => Promise<{ ok: boolean; youtubeLoaded?: boolean }>;
  pickModuleZip?: () => Promise<{ ok: boolean; filePath?: string; canceled?: boolean }>;
  pickDownloadDir?: () => Promise<{ ok: boolean; dirPath?: string; canceled?: boolean }>;
  getDefaultDownloadDir?: () => Promise<{ ok: boolean; dirPath: string; activeDirPath: string }>;
  setWatchPartyActive?: (active: boolean) => Promise<boolean>;
  getCoreUpdateStatus?: () => Promise<ICoreUpdateStatus>;
  isPortable?: () => Promise<{ portable: boolean; dataDir: string }>;
  getStartupNotify?: () => Promise<{ ok: boolean; openAtLogin: boolean; supported: boolean; portable?: boolean }>;
  setStartupNotify?: (enabled: boolean) => Promise<{ ok: boolean; openAtLogin?: boolean; message?: string }>;
  testEpisodeNotification?: (opts?: { mode?: 'auto' | 'single' | 'multi' }) => Promise<{ ok: boolean; message?: string }>;
  checkCoreUpdate?: () => Promise<{ ok: boolean; state?: ICoreUpdateStatus; message?: string }>;
  downloadCoreUpdate?: () => Promise<{ ok: boolean; state?: ICoreUpdateStatus; message?: string }>;
  installCoreUpdate?: () => Promise<{ ok: boolean; blockedByWatchParty?: boolean; message?: string }>;
  onCoreUpdateStatus?: (cb: (status: ICoreUpdateStatus) => void) => () => void;
  manga?: {
    open: (opts: {
      url: string;
      bounds?: { x: number; y: number; width: number; height: number };
      adblockEnabled?: boolean;
      allowedHosts?: string[];
      adBlockDomains?: string[];
    }) => Promise<{ ok: boolean; error?: string }>;
    setBounds: (bounds: { x: number; y: number; width: number; height: number }) => Promise<{ ok: boolean }>;
    navigate: (opts: { action: 'back' | 'forward' | 'reload' | 'load'; url?: string }) => Promise<{ ok: boolean }>;
    close: () => Promise<{ ok: boolean }>;
    clearData: () => Promise<{ ok: boolean; error?: string }>;
    onState: (cb: (st: { url: string; title: string; canGoBack: boolean; canGoForward: boolean; loading: boolean }) => void) => () => void;
    onEventAck: (cb: (ack: Record<string, unknown>) => void) => () => void;
  };
}

/* --- App Manga (Fase 3) --- */
export interface IMangaSiteEntry {
  id: string;
  domain: string;
  name: string;
  base_url: string;
  hosts: string[];
  lang?: string;
  description?: string;
  ad_block_domains?: string[];
  enabled: boolean;
  custom?: boolean;
}

export interface IMangaSeries {
  id: string;
  title: string;
  type: string;
  cover_url: string;
  publication_status?: 'ongoing' | 'completed' | 'hiatus' | 'unknown' | string;
  mu_id?: string | null;
  al_id?: string | null;
  md_id?: string | null;
  updated_at?: string;
}

export interface IMangaSiteSeries {
  id: string;
  series_id: string;
  site_id: string;
  slug: string;
  url: string;
  title?: string;
}

export interface IMangaProgress {
  series_id: string;
  site_series_id: string;
  site_id: string;
  url: string;
  chapter_text: string;
  chapter_num: number;
  img_index: number;
  scroll_ratio?: number;
  page_num?: number;
  total_pages?: number;
  reading_mode?: string;
  ratio: number;
  read_at: string;
  updated_at: string;
}

export interface IMangaLastRead {
  url: string;
  site_id: string;
  site_name?: string;
  chapter_text: string;
  chapter_num: number;
  img_index: number;
  total_imgs?: number;
  scroll_ratio?: number;
  page_num?: number;
  total_pages?: number;
  reading_mode?: string;
  ratio?: number;
  updated_at?: string;
}

export interface IMangaMuCandidate {
  mu_id: string;
  title: string;
  year?: string;
  latest_chapter?: string | number | null;
  url?: string;
  cover_url?: string;
}

export interface IMangaReleaseInfo {
  check_state?: 'never_checked' | 'up_to_date' | 'has_new' | 'source_error' | 'needs_verification' | 'match_uncertain' | string;
  source_scope?: 'local' | 'global' | string;
  latest_chapter_text: string;
  latest_chapter_num: number;
  latest_chapter_lang: string;
  latest_chapter_source: string;
  latest_chapter_url: string;
  next_unread_chapter_text?: string;
  next_unread_chapter_url?: string;
  has_new_chapters: boolean;
  unread_count: number;
  match_confidence?: string;
  mu_candidates?: IMangaMuCandidate[];
  error_message?: string;
  checked_at: string;
}

export interface IMangaLibraryItem {
  series: IMangaSeries;
  library: {
    series_id: string;
    status: string;
    publication_status?: 'ongoing' | 'completed' | 'hiatus' | 'unknown' | string;
    preferred_lang?: 'all' | 'it' | 'en' | string;
    notify_enabled?: boolean;
    tracked: boolean;
    updated_at: string;
  };
  progress: IMangaProgress | null;
  last_read?: IMangaLastRead | null;
  release_info?: IMangaReleaseInfo;
  site_series: IMangaSiteSeries[];
}

export interface IMangaChapterBookmark {
  id: string;
  url: string;
  site_id: string;
  site_name: string;
  series_id: string;
  series_title: string;
  chapter_text: string;
  chapter_num: number;
  img_index: number;
  scroll_ratio?: number;
  page_num?: number;
  total_pages?: number;
  reading_mode?: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface IMangaPageStatus {
  ok?: boolean;
  series_id: string;
  tracked: boolean;
  bookmarked: boolean;
  bookmark_id?: string | null;
}

export interface IMangaHistoryEntry {
  url: string;
  site_id: string;
  site_name: string;
  series_id: string;
  series_title: string;
  chapter_text: string;
  chapter_num: number;
  img_index: number;
  total_imgs?: number;
  scroll_ratio?: number;
  page_num?: number;
  total_pages?: number;
  reading_mode?: string;
  ratio: number;
  visited_at: string;
}

export interface IMangaMetadataMatch {
  provider: 'anilist' | 'mangaupdates' | 'mangadex' | string;
  canonical_id: string;
  mu_id?: string | null;
  al_id?: string | null;
  md_id?: string | null;
  title: string;
  type: string;
  cover_url: string;
  latest_chapter?: string | number | null;
}

export interface IMangaOverviewResponse {
  ok: true;
  sites: IMangaSiteEntry[];
  library: IMangaLibraryItem[];
  ongoing_series?: IMangaLibraryItem[];
  completed_series?: IMangaLibraryItem[];
  new_chapters_count?: number;
  last_release_check_at?: string;
  chapter_bookmarks: IMangaChapterBookmark[];
  history: IMangaHistoryEntry[];
  history_enabled?: boolean;
  thresholds: {
    read_scroll_ratio: number;
    read_dwell_sec: number;
    history_delay_sec: number;
    auto_track_saved: boolean;
    adblock_enabled: boolean;
  };
}

declare global {
  interface Window {
    scena?: IScenaElectronBridge;
    __scenaRemoteExec?: (cmd: Record<string, unknown>) => Promise<Record<string, unknown>> | Record<string, unknown>;
    __scenaAutoFullscreen?: boolean;
  }
}


