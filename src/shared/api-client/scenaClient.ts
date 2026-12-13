import type {
  IAccountSyncStatus,
  IAnimeCalendarResponse,
  IAnimeDetail,
  IAnimeEpisode,
  IAnimeFiltersResponse,
  IAnimeRelation,
  IAnimeItem,
  IAnimeLatestEpisode,
  IAnimeStreamPlayback,
  IBackendInfo,
  IBookmarkItem,
  IBookmarksResponse,
  ICastDevice,
  ICastMediaPayload,
  ICastPreparedUrls,
  ICastProvidersResponse,
  ICastSession,
  ICastState,
  CastProviderId,
  IMovieTvArchiveResponse,
  IMovieTvFiltersResponse,
  IMovieTvSlider,
  IMovieTvStreamPlayback,
  IMovieTvTitle,
  IMovieTvTitleDetail,
  IScenaApiError,
  ISettingsData,
  ISettingsResponse,
  ISportCacheStatus,
  ISportCategory,
  ISportMatch,
  ISportMatchDetails,
  ISportStreamPlayback,
  ISkipSegmentsResponse,
  IMangaChapterBookmark,
  IMangaMetadataMatch,
  IMangaOverviewResponse,
  IMangaPageStatus,
  IStoreOverview,
  ITwitchAdblockDiagnostics,
  ITwitchAuthStatus,
  ITwitchCategory,
  ITwitchChannelPoints,
  ITwitchChatMessage,
  ITwitchChatSseFrame,
  ITwitchClipBufferStatus,
  ITwitchClipResult,
  ITwitchDeviceStart,
  ITwitchEmoteCatalog,
  ITwitchLiveExtras,
  ITwitchStreamCard,
  ITwitchStreamPlayback,
  ITwitchVod,
  ITwixySettings,
  IWatchHistoryItem,
  IWatchHistoryResponse,
  IWatchPartySseMessage,
  IWatchPartyState,
  IYouTubeAuthStatus,
  IYouTubeChannelSummary,
  IYouTubeComment,
  IYouTubeCommentRepliesResponse,
  IYouTubeCommentsResponse,
  IYouTubeConnectionTestResult,
  IYouTubeDeviceAuthPoll,
  IYouTubeDeviceAuthStart,
  IYouTubeDownloadOptionsResponse,
  IYouTubeFreeTubeSettings,
  IYouTubePlaylist,
  IYouTubePost,
  IYouTubeStoreState,
  IYouTubeStream,
  IYouTubeVideo,
  IYouTubeVideoEngagement,
  ScenaSource,
  YouTubeContentTab,
  YouTubeRating,
} from '@/shared/types/scena.types';

export class ScenaApiException extends Error {
  public readonly code: string;
  public readonly retryable: boolean;
  public readonly authRequired: boolean;
  public readonly details?: Record<string, unknown>;

  constructor(err: IScenaApiError) {
    super(err.message || 'Errore sconosciuto');
    this.name = 'ScenaApiException';
    this.code = err.error_code || 'INTERNAL_ERROR';
    this.retryable = Boolean(err.retryable);
    this.authRequired = Boolean(err.auth_required) || this.code === 'YOUTUBE_AUTH_EXPIRED';
    this.details = err.details;
  }
}

class ScenaApiClient {
  private baseUrl = '';
  private token = '';
  private pythonVersion = '';

  public configure(info: IBackendInfo): void {
    this.baseUrl = info.baseUrl.replace(/\/+$/, '');
    this.token = info.token;
    this.pythonVersion = info.python;
  }

  public isConfigured(): boolean {
    return Boolean(this.baseUrl && this.token);
  }

  public getPythonVersion(): string {
    return this.pythonVersion;
  }

  public buildYouTubeEmbedBridgeUrl(videoId: string, startSec = 0, paused = false): string {
    if (!this.isConfigured() || !videoId) return '';
    const params = new URLSearchParams({
      v: videoId,
      autoplay: paused ? '0' : '1',
      paused: paused ? '1' : '0',
      start: String(Math.max(0, Math.floor(startSec || 0))),
      token: this.token,
    });
    return `${this.baseUrl}/api/v1/youtube/embed?${params.toString()}`;
  }

  private async request<T>(method: 'GET' | 'POST' | 'DELETE', path: string, body?: unknown): Promise<T> {
    if (!this.isConfigured()) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'BACKEND_NOT_READY',
        message: 'Backend locale non ancora inizializzato.',
        retryable: true,
      });
    }

    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        method,
        headers: {
          'X-Scena-Token': this.token,
          ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        },
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
    } catch (err) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'OFFLINE',
        message: `Connessione assente o backend locale non raggiungibile: ${err instanceof Error ? err.message : String(err)}`,
        retryable: true,
      });
    }

    let data: unknown;
    try {
      data = await response.json();
    } catch {
      throw new ScenaApiException({
        ok: false,
        error_code: 'INVALID_RESPONSE',
        message: `Risposta HTTP ${response.status} non valida dal backend.`,
        retryable: true,
      });
    }

    if (!response.ok || (typeof data === 'object' && data !== null && (data as { ok?: boolean }).ok === false)) {
      const apiErr = data as Partial<IScenaApiError>;
      throw new ScenaApiException({
        ok: false,
        error_code: apiErr.error_code || `HTTP_${response.status}`,
        message: apiErr.message || `Errore HTTP ${response.status}`,
        retryable: apiErr.retryable ?? true,
        auth_required: apiErr.auth_required,
        details: apiErr.details,
      });
    }

    return data as T;
  }

  /* --- Settings --- */
  public getSettings(): Promise<ISettingsResponse> {
    return this.request<ISettingsResponse>('GET', '/api/v1/settings');
  }

  public updateSettings(patch: Partial<ISettingsData>): Promise<ISettingsResponse> {
    return this.request<ISettingsResponse>('POST', '/api/v1/settings', patch);
  }

  public resetSettingsSection(section: string): Promise<ISettingsResponse & { section: string; reset_keys: string[] }> {
    return this.request<ISettingsResponse & { section: string; reset_keys: string[] }>('POST', '/api/v1/settings/reset-section', { section });
  }

  /* --- Account SCENA & Cloud Sync (Fase 2 — Supabase Free + RLS) --- */
  public getAccountStatus(): Promise<IAccountSyncStatus> {
    return this.request('GET', '/api/v1/account/status');
  }

  public registerAccount(email: string, password: string): Promise<IAccountSyncStatus> {
    return this.request('POST', '/api/v1/account/register', { email, password });
  }

  public loginAccount(email: string, password: string): Promise<IAccountSyncStatus> {
    return this.request('POST', '/api/v1/account/login', { email, password });
  }

  public requestPasswordRecoveryOtp(email: string): Promise<{ ok: true; message: string }> {
    return this.request('POST', '/api/v1/account/recovery/request', { email });
  }

  public confirmPasswordRecoveryOtp(email: string, otpCode: string, newPassword: string): Promise<IAccountSyncStatus> {
    return this.request('POST', '/api/v1/account/recovery/confirm', {
      email,
      otp_code: otpCode,
      new_password: newPassword,
    });
  }

  public changeAccountPassword(newPassword: string): Promise<{ ok: true; message: string }> {
    return this.request('POST', '/api/v1/account/password/change', { new_password: newPassword });
  }

  public logoutAccount(allDevices = false): Promise<IAccountSyncStatus> {
    return this.request('POST', '/api/v1/account/logout', { all_devices: allDevices });
  }

  public deleteAccount(confirmPhrase: string): Promise<IAccountSyncStatus> {
    return this.request('POST', '/api/v1/account/delete', { confirm_phrase: confirmPhrase });
  }

  public syncAccountNow(wifi = true): Promise<IAccountSyncStatus> {
    return this.request('POST', '/api/v1/account/sync/now', { manual: true, wifi });
  }

  public restoreBookmarksPreMergeBackup(): Promise<{ ok: true; restored_count: number; status: IAccountSyncStatus }> {
    return this.request('POST', '/api/v1/account/sync/restore-backup', {});
  }

  public resetAccountSyncState(): Promise<IAccountSyncStatus> {
    return this.request('POST', '/api/v1/account/sync/reset', {});
  }

  /* --- YouTube (Electron IPC su Desktop, Backend Python Innertube /api/v1/youtube/* su Android/Mobile) --- */
  private getElectronYouTubeBridge() {
    return window.scena?.youtube ?? null;
  }

  public async getYouTubeRecommendedHome(
    tab: YouTubeContentTab = 'videos',
    continuation = ''
  ): Promise<{ ok: true; tab?: string; region?: string; videos: IYouTubeVideo[]; posts?: IYouTubePost[]; continuation?: string; has_more?: boolean; feed_state?: 'ok' | 'empty' }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      const qs = new URLSearchParams({ tab, ...(continuation ? { continuation } : {}) });
      return this.request('GET', `/api/v1/youtube/recommended-home?${qs.toString()}`);
    }
    if (!bridge.getRecommendedHome) {
      const fallback = await this.getYouTubeHome(tab);
      return { ...fallback, continuation: '', has_more: false };
    }
    const res = await bridge.getRecommendedHome(tab, continuation);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeHome(tab: YouTubeContentTab = 'videos'): Promise<{ ok: true; tab?: string; videos: IYouTubeVideo[]; posts?: IYouTubePost[] }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('GET', `/api/v1/youtube/home?tab=${encodeURIComponent(tab)}`);
    }
    const res = await bridge.getHome(tab);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async searchYouTube(
    query: string,
    tab: YouTubeContentTab | 'channels' = 'videos'
  ): Promise<{ ok: true; query: string; tab?: string; videos: IYouTubeVideo[]; channels?: IYouTubeChannelSummary[]; posts?: IYouTubePost[] }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      const qs = new URLSearchParams({ q: query, tab });
      return this.request('GET', `/api/v1/youtube/search?${qs.toString()}`);
    }
    const res = await bridge.search(query, tab);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeChannel(
    channelId: string,
    tab: YouTubeContentTab = 'videos'
  ): Promise<{ ok: true; tab: string; channel: IYouTubeChannelSummary; videos: IYouTubeVideo[]; posts: IYouTubePost[] }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      const qs = new URLSearchParams({ id: channelId, tab });
      return this.request('GET', `/api/v1/youtube/channel?${qs.toString()}`);
    }
    const res = await bridge.getChannel(channelId, tab);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeSubscriptionsFeed(
    tab: YouTubeContentTab = 'videos',
    force = false
  ): Promise<{ ok: true; tab: string; subscriptions_count: number; videos: IYouTubeVideo[]; posts: IYouTubePost[] }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      const qs = new URLSearchParams({ tab, force: force ? '1' : '0' });
      return this.request('GET', `/api/v1/youtube/subscriptions/feed?${qs.toString()}`);
    }
    const res = await bridge.getSubscriptionsFeed(tab, force);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeState(): Promise<IYouTubeStoreState> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('GET', '/api/v1/youtube/state');
    }
    const res = await bridge.getState();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeAuthStatus(): Promise<IYouTubeAuthStatus> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('GET', '/api/v1/youtube/auth/status');
    }
    if (!bridge.getAuthStatus) {
      return { ok: true, authenticated: false, account_name: '', account_handle: '', account_avatar: '' };
    }
    const res = await bridge.getAuthStatus();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async startYouTubeDeviceAuth(): Promise<IYouTubeDeviceAuthStart> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/auth/device/start', {});
    }
    if (!bridge.startDeviceAuth) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Login YouTube con codice non disponibile in questa versione del modulo.',
        retryable: false,
      });
    }
    const res = await bridge.startDeviceAuth();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async pollYouTubeDeviceAuth(): Promise<IYouTubeDeviceAuthPoll> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/auth/device/poll', {});
    }
    if (!bridge.pollDeviceAuth) {
      return { ok: true, status: 'idle', authenticated: false };
    }
    const res = await bridge.pollDeviceAuth();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async loginYouTubeWithToken(rawInput: string): Promise<IYouTubeAuthStatus> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/auth/token', { raw_input: rawInput });
    }
    if (!bridge.loginWithToken) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Login YouTube con cookie/token F12 non disponibile in questa versione del modulo.',
        retryable: false,
      });
    }
    const res = await bridge.loginWithToken(rawInput);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async logoutYouTubeAuth(): Promise<IYouTubeAuthStatus> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/auth/logout', {});
    }
    if (!bridge.logoutAuth) {
      return { ok: true, authenticated: false, account_name: '', account_handle: '', account_avatar: '' };
    }
    const res = await bridge.logoutAuth();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async testYouTubeConnection(): Promise<IYouTubeConnectionTestResult> {
    const bridge = this.getElectronYouTubeBridge();
    if (bridge?.testConnection) {
      const res = await bridge.testConnection();
      if (!res.ok) throw new ScenaApiException(res);
      return res;
    }
    return this.request('POST', '/api/v1/youtube/auth/test', {});
  }

  public async getYouTubeDiagnosticLogs(): Promise<{ ok: true; logs: string[] }> {
    const bridge = this.getElectronYouTubeBridge();
    if (bridge?.getDiagnostics) {
      const res = await bridge.getDiagnostics();
      if (!res.ok) throw new ScenaApiException(res);
      return res;
    }
    return this.request('GET', '/api/v1/youtube/diagnostics');
  }

  public async clearYouTubeDiagnosticLogs(): Promise<{ ok: true; logs: string[] }> {
    const bridge = this.getElectronYouTubeBridge();
    if (bridge?.clearDiagnostics) {
      const res = await bridge.clearDiagnostics();
      if (!res.ok) throw new ScenaApiException(res);
      return res;
    }
    return this.request('POST', '/api/v1/youtube/diagnostics/clear', {});
  }

  public async syncYouTubeAccountSubscriptions(): Promise<{ ok: true; synced: number; subscriptions: IYouTubeChannelSummary[] }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/subscriptions/sync', {});
    }
    if (!bridge.syncAccountSubscriptions) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Sincronizzazione iscrizioni YouTube non disponibile.',
        retryable: false,
      });
    }
    const res = await bridge.syncAccountSubscriptions();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeVideoEngagement(videoId: string): Promise<IYouTubeVideoEngagement> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('GET', `/api/v1/youtube/engagement?v=${encodeURIComponent(videoId)}`);
    }
    if (!bridge.getVideoEngagement) {
      return { ok: true, video_id: videoId, authenticated: false, like_count_text: '', rating: 'none' };
    }
    const res = await bridge.getVideoEngagement(videoId);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async rateYouTubeVideo(videoId: string, rating: YouTubeRating): Promise<{ ok: true; video_id: string; rating: YouTubeRating }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/rate', { video_id: videoId, rating });
    }
    if (!bridge.rateVideo) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Funzione Mi piace / Non mi piace non disponibile.',
        retryable: false,
      });
    }
    const res = await bridge.rateVideo(videoId, rating);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeComments(videoId: string): Promise<IYouTubeCommentsResponse> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('GET', `/api/v1/youtube/comments?v=${encodeURIComponent(videoId)}`);
    }
    if (!bridge.getVideoComments) {
      return { ok: true, video_id: videoId, comments: [] };
    }
    const res = await bridge.getVideoComments(videoId);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async postYouTubeComment(videoId: string, text: string): Promise<{ ok: true; comment: IYouTubeComment }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/comments/post', { video_id: videoId, text });
    }
    if (!bridge.postVideoComment) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Invio commenti non disponibile.',
        retryable: false,
      });
    }
    const res = await bridge.postVideoComment(videoId, text);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeCommentReplies(videoId: string, commentId: string, continuation = ''): Promise<IYouTubeCommentRepliesResponse> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      const qs = new URLSearchParams({ v: videoId, comment_id: commentId, continuation });
      return this.request('GET', `/api/v1/youtube/comments/replies?${qs.toString()}`);
    }
    if (!bridge.getCommentReplies) return { ok: true, video_id: videoId, comment_id: commentId, replies: [] };
    const res = await bridge.getCommentReplies(videoId, commentId, continuation);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async replyYouTubeComment(videoId: string, commentId: string, replyParams: string, text: string): Promise<{ ok: true; reply: IYouTubeComment }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      throw new ScenaApiException({ ok: false, error_code: 'NOT_SUPPORTED_MOBILE', message: 'Risposta ai commenti non ancora supportata su mobile.', retryable: false });
    }
    if (!bridge.replyToComment) throw new ScenaApiException({ ok: false, error_code: 'IPC_UNAVAILABLE', message: 'Risposta ai commenti non disponibile.', retryable: false });
    const res = await bridge.replyToComment(videoId, commentId, replyParams, text);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async likeYouTubeComment(videoId: string, commentId: string, likeAction: string, liked: boolean): Promise<{ ok: true; comment_id: string; liked: boolean }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      throw new ScenaApiException({ ok: false, error_code: 'NOT_SUPPORTED_MOBILE', message: 'Mi piace ai commenti non ancora supportato su mobile.', retryable: false });
    }
    if (!bridge.likeComment) throw new ScenaApiException({ ok: false, error_code: 'IPC_UNAVAILABLE', message: 'Mi piace ai commenti non disponibile.', retryable: false });
    const res = await bridge.likeComment(videoId, commentId, likeAction, liked);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async deleteYouTubeComment(
    videoId: string,
    commentId: string,
    deleteAction = '',
    parentCommentId = ''
  ): Promise<{ ok: true; comment_id: string; local_only?: boolean }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      throw new ScenaApiException({ ok: false, error_code: 'NOT_SUPPORTED_MOBILE', message: 'Eliminazione commenti non ancora supportata su mobile.', retryable: false });
    }
    if (!bridge.deleteComment) {
      throw new ScenaApiException({ ok: false, error_code: 'IPC_UNAVAILABLE', message: 'Eliminazione commenti non disponibile.', retryable: false });
    }
    const res = await bridge.deleteComment(videoId, commentId, deleteAction, parentCommentId);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeDownloadOptions(videoId: string): Promise<IYouTubeDownloadOptionsResponse> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge || !bridge.getDownloadOptions) {
      throw new ScenaApiException({ ok: false, error_code: 'IPC_UNAVAILABLE', message: 'Download MP3/MP4 locale disponibile solo su Desktop.', retryable: false });
    }
    const res = await bridge.getDownloadOptions(videoId);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async reportYouTubePlayback(videoId: string, posSec = 0): Promise<{ ok: true; reported: boolean }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/playback', { video_id: videoId, pos_sec: posSec });
    }
    if (!bridge.reportPlayback) {
      return { ok: true, reported: false };
    }
    const res = await bridge.reportPlayback(videoId, posSec);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async toggleYouTubeSubscription(
    channel: IYouTubeChannelSummary
  ): Promise<{ ok: true; subscribed: boolean; subscriptions: IYouTubeChannelSummary[] }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/subscriptions/toggle', { channel });
    }
    const res = await bridge.toggleSubscription(channel);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async createYouTubePlaylist(name: string): Promise<{ ok: true; playlist: IYouTubePlaylist; playlists: IYouTubePlaylist[] }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/playlists/create', { name });
    }
    const res = await bridge.createPlaylist(name);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async deleteYouTubePlaylist(id: string): Promise<{ ok: true; playlists: IYouTubePlaylist[] }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/playlists/delete', { id });
    }
    const res = await bridge.deletePlaylist(id);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async toggleYouTubePlaylistVideo(
    playlistId: string,
    video: IYouTubeVideo
  ): Promise<{ ok: true; added: boolean; playlists: IYouTubePlaylist[] }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/playlists/toggle-video', { playlist_id: playlistId, video });
    }
    const res = await bridge.togglePlaylistVideo(playlistId, video);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async clearYouTubeHistory(videoId = ''): Promise<{ ok: true; history: IYouTubeVideo[] }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/history/clear', { video_id: videoId });
    }
    const res = await bridge.clearHistory(videoId);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async updateYouTubeSettings(
    patch: Partial<IYouTubeFreeTubeSettings>
  ): Promise<{ ok: true; settings: IYouTubeFreeTubeSettings }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('POST', '/api/v1/youtube/settings', { patch });
    }
    const res = await bridge.updateSettings(patch);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async importFromFreeTube(): Promise<IYouTubeStoreState & { imported: { subscriptions: number; playlists: number; history: number } }> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      throw new ScenaApiException({ ok: false, error_code: 'NOT_SUPPORTED_MOBILE', message: 'Importazione da FreeTube desktop disponibile solo su PC.', retryable: false });
    }
    const res = await bridge.importFromFreeTube();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeStream(videoId: string): Promise<IYouTubeStream> {
    const bridge = this.getElectronYouTubeBridge();
    if (!bridge) {
      return this.request('GET', `/api/v1/youtube/stream?v=${encodeURIComponent(videoId)}`);
    }
    const res = await bridge.getStream(videoId);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  /* --- Twitch --- */
  public getTwitchAuthStatus(): Promise<ITwitchAuthStatus> {
    return this.request('GET', '/api/v1/twitch/auth/status');
  }

  public startTwitchDeviceAuth(): Promise<ITwitchDeviceStart> {
    return this.request('POST', '/api/v1/twitch/auth/device', {});
  }

  public pollTwitchDeviceAuth(deviceCode: string): Promise<{
    ok: true;
    status: 'pending' | 'authorized' | 'expired';
    message?: string;
    authenticated?: boolean;
    user?: ITwitchAuthStatus['user'];
  }> {
    return this.request('POST', '/api/v1/twitch/auth/poll', { device_code: deviceCode });
  }

  public loginTwitchWithToken(token: string): Promise<ITwitchAuthStatus> {
    return this.request('POST', '/api/v1/twitch/auth/token', { token });
  }

  public logoutTwitch(): Promise<ITwitchAuthStatus> {
    return this.request('POST', '/api/v1/twitch/auth/logout', {});
  }

  public getTwitchFollowed(): Promise<{
    ok: true;
    authenticated: boolean;
    streams: ITwitchStreamCard[];
  }> {
    return this.request('GET', '/api/v1/twitch/followed');
  }

  public getTwitchFavorites(): Promise<{
    ok: true;
    favorites: string[];
    streams: ITwitchStreamCard[];
  }> {
    return this.request('GET', '/api/v1/twitch/favorites');
  }

  public toggleTwitchFavorite(channel: string): Promise<{
    ok: true;
    channel: string;
    is_favorite: boolean;
    favorites: string[];
  }> {
    return this.request('POST', '/api/v1/twitch/favorites/toggle', { channel });
  }

  /**
   * Copertine reali e aggiornate per live/VOD (Home «La tua attività») e immagini profilo dei canali
   * (Bookmark, streamer offline). Una sola chiamata batch: per ogni voce il backend sceglie
   * anteprima live attuale → miniatura VOD (personalizzata dal creator o automatica) → immagine offline.
   */
  public getTwitchCovers(items: Array<{ key: string; login?: string; vod_id?: string }>): Promise<{
    ok: true;
    covers: Record<
      string,
      {
        cover_url: string;
        kind: 'live' | 'vod' | 'offline' | '';
        is_live: boolean;
        avatar_url: string;
        login: string;
        display_name: string;
      }
    >;
  }> {
    return this.request('POST', '/api/v1/twitch/covers', { items });
  }

  public getTwitchCategories(query = '', limit = 60): Promise<{
    ok: true;
    query: string;
    categories: ITwitchCategory[];
  }> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (query.trim()) params.set('q', query.trim());
    return this.request('GET', `/api/v1/twitch/categories?${params.toString()}`);
  }

  public getTwitchHome(category = '', limit = 36): Promise<{
    ok: true;
    active_category: string;
    categories: ITwitchCategory[];
    streams: ITwitchStreamCard[];
  }> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (category) params.set('category', category);
    return this.request('GET', `/api/v1/twitch/home?${params.toString()}`);
  }

  public searchTwitch(query: string): Promise<{ ok: true; query: string; streams: ITwitchStreamCard[] }> {
    return this.request('GET', `/api/v1/twitch/search?q=${encodeURIComponent(query)}`);
  }

  public getTwitchVods(channel: string): Promise<{ ok: true; channel: string; vods: ITwitchVod[] }> {
    return this.request('GET', `/api/v1/twitch/vods?channel=${encodeURIComponent(channel)}`);
  }

  public getTwitchLiveStream(channel: string, quality = ''): Promise<ITwitchStreamPlayback> {
    const params = new URLSearchParams({ channel });
    if (quality) params.set('quality', quality);
    return this.request('GET', `/api/v1/twitch/stream?${params.toString()}`);
  }

  public getTwitchVodStream(vodId: string, channel = '', quality = ''): Promise<ITwitchStreamPlayback> {
    const params = new URLSearchParams({ vod_id: vodId });
    if (channel) params.set('channel', channel);
    if (quality) params.set('quality', quality);
    return this.request('GET', `/api/v1/twitch/vod-stream?${params.toString()}`);
  }

  public getTwixySettings(): Promise<{ ok: true; settings: ITwixySettings }> {
    return this.request('GET', '/api/v1/twitch/settings');
  }

  public updateTwixySettings(patch: Partial<ITwixySettings>): Promise<{ ok: true; settings: ITwixySettings }> {
    return this.request('POST', '/api/v1/twitch/settings', patch);
  }

  public getTwitchEmotes(channel: string): Promise<ITwitchEmoteCatalog> {
    return this.request('GET', `/api/v1/twitch/emotes?channel=${encodeURIComponent(channel)}`);
  }

  public getTwitchLiveExtras(channel: string): Promise<ITwitchLiveExtras> {
    return this.request('GET', `/api/v1/twitch/live-extras?channel=${encodeURIComponent(channel)}`);
  }

  public sendTwitchChatMessage(channel: string, text: string): Promise<{ ok: true; message: ITwitchChatMessage }> {
    return this.request('POST', '/api/v1/twitch/chat/send', { channel, text });
  }

  public getTwitchClipStatus(channel: string): Promise<ITwitchClipBufferStatus> {
    return this.request('GET', `/api/v1/twitch/clip/status?channel=${encodeURIComponent(channel)}`);
  }

  public createTwitchClip(channel: string, title = '', durationSec = 30): Promise<ITwitchClipResult> {
    return this.request('POST', '/api/v1/twitch/clip', { channel, title, duration_sec: durationSec });
  }

  public getTwitchChannelPoints(channel: string): Promise<ITwitchChannelPoints> {
    return this.request('GET', `/api/v1/twitch/points?channel=${encodeURIComponent(channel)}`);
  }

  public claimTwitchPointsBonus(channelId: string, claimId: string): Promise<{ ok: true; bonus?: number }> {
    return this.request('POST', '/api/v1/twitch/points/claim', { channel_id: channelId, claim_id: claimId });
  }

  public redeemTwitchReward(payload: {
    channel_id: string;
    reward_id: string;
    title?: string;
    cost?: number;
    text_input?: string;
  }): Promise<{ ok: true }> {
    return this.request('POST', '/api/v1/twitch/points/redeem', payload);
  }

  public launchTwitchMpv(payload: {
    channel: string;
    quality?: string;
    stream_url?: string;
    display_name?: string;
    parent_hwnd?: number;
    x?: number;
    y?: number;
    width?: number;
    height?: number;
    volume?: number;
    muted?: boolean;
    paused?: boolean;
  }): Promise<{ ok: boolean; embedded?: boolean; turbo_level?: number; cancelled?: boolean }> {
    if (!window.scena) {
      return Promise.resolve({ ok: false, embedded: false, cancelled: true });
    }
    return this.request('POST', '/api/v1/twitch/mpv/launch', payload);
  }

  public setTwitchMpvBounds(payload: {
    x: number;
    y: number;
    width: number;
    height: number;
    visible: boolean;
  }): Promise<{ ok: boolean; pip?: boolean }> {
    if (!window.scena || !this.isConfigured()) {
      return Promise.resolve({ ok: true });
    }
    return this.request('POST', '/api/v1/twitch/mpv/bounds', payload);
  }

  public setTwitchMpvPip(payload: {
    enabled: boolean;
    width?: number;
    height?: number;
    title?: string;
  }): Promise<{ ok: boolean; pip?: boolean }> {
    if (!window.scena || !this.isConfigured()) {
      return Promise.resolve({ ok: true, pip: false });
    }
    return this.request('POST', '/api/v1/twitch/mpv/pip', payload);
  }

  public sendTwitchMpvCommand(action: string, value?: unknown): Promise<{ ok: boolean }> {
    if (!window.scena || !this.isConfigured()) {
      return Promise.resolve({ ok: true });
    }
    return this.request('POST', '/api/v1/twitch/mpv/command', { action, value });
  }

  public stopTwitchMpv(): Promise<{ ok: boolean }> {
    if (!window.scena || !this.isConfigured()) {
      return Promise.resolve({ ok: true });
    }
    return this.request('POST', '/api/v1/twitch/mpv/stop', {});
  }

  public getTwitchAdblockStatus(): Promise<ITwitchAdblockDiagnostics> {
    return this.request('GET', '/api/v1/twitch/adblock/status');
  }

  public subscribeTwitchChat(channel: string, onFrame: (frame: ITwitchChatSseFrame) => void): () => void {
    if (!this.isConfigured() || !channel) return () => { };
    const url = `${this.baseUrl}/api/v1/twitch/chat/events?channel=${encodeURIComponent(channel)}&token=${encodeURIComponent(this.token)}`;
    const es = new EventSource(url);
    const handle = (ev: MessageEvent) => {
      try {
        onFrame(JSON.parse(ev.data) as ITwitchChatSseFrame);
      } catch { }
    };
    es.addEventListener('chat', handle);
    return () => es.close();
  }

  /* --- Sport --- */
  public getSportMatches(opts: {
    sportType?: number;
    italyOnly?: boolean;
    query?: string;
    liveOnly?: boolean;
    force?: boolean;
    liveRefresh?: boolean;
  } = {}): Promise<{
    ok: true;
    counts: Record<string, number>;
    italian_count?: number;
    all_count?: number;
    sports: ISportCategory[];
    matches: ISportMatch[];
    total: number;
    updated_at?: number;
    live_updated_at?: number;
    from_cache?: boolean;
    is_stale?: boolean;
    refreshing?: boolean;
  }> {
    const params = new URLSearchParams();
    if (opts.sportType) params.set('sport_type', String(opts.sportType));
    if (opts.italyOnly) params.set('italy_only', '1');
    if (opts.query) params.set('q', opts.query);
    if (opts.liveOnly) params.set('live_only', '1');
    if (opts.force) params.set('force', '1');
    if (opts.liveRefresh) params.set('live_refresh', '1');
    const qs = params.toString();
    return this.request('GET', `/api/v1/sport/matches${qs ? `?${qs}` : ''}`);
  }

  public getSportCacheStatus(): Promise<ISportCacheStatus> {
    return this.request('GET', '/api/v1/sport/cache/status');
  }

  public clearSportCache(target: 'logos' | 'data' | 'all'): Promise<ISportCacheStatus> {
    return this.request('POST', '/api/v1/sport/cache/clear', { target });
  }

  public getSportMatchDetails(matchId: number, sportType = 1): Promise<ISportMatchDetails> {
    const params = new URLSearchParams({ match_id: String(matchId), sport_type: String(sportType) });
    return this.request('GET', `/api/v1/sport/match-details?${params.toString()}`);
  }

  public getSportStream(matchId: number, sportType = 1, streamIndex = 0): Promise<ISportStreamPlayback> {
    const params = new URLSearchParams({
      match_id: String(matchId),
      sport_type: String(sportType),
      stream_index: String(streamIndex),
    });
    return this.request('GET', `/api/v1/sport/stream?${params.toString()}`);
  }

  /* --- Anime --- */
  public getAnimeHome(page = 1): Promise<{
    ok: true;
    page?: number;
    latest_has_more?: boolean;
    recent_has_more?: boolean;
    latest_episodes: IAnimeLatestEpisode[];
    recently_added: IAnimeItem[];
    popular?: IAnimeItem[];
    ongoing?: IAnimeItem[];
  }> {
    return this.request('GET', `/api/v1/anime/home?page=${page}`);
  }

  public getAnimeGenres(): Promise<{ ok: true; genres: string[] }> {
    return this.request('GET', '/api/v1/anime/genres');
  }

  public getAnimeFilters(force = false): Promise<IAnimeFiltersResponse> {
    return this.request('GET', `/api/v1/anime/filters${force ? '?force=1' : ''}`);
  }

  public getAnimeArchive(filters: {
    query?: string;
    status?: string;
    genre?: string;
    studio?: string;
    letter?: string;
    format?: string;
    season?: string;
    year?: string;
    lang?: string;
    sort?: string;
    page?: number;
  }): Promise<{ ok: true; page: number; total?: number; has_more?: boolean; results: IAnimeItem[] }> {
    const params = new URLSearchParams();
    if (filters.query) params.set('q', filters.query);
    if (filters.status) params.set('status', filters.status);
    if (filters.genre) params.set('genre', filters.genre);
    if (filters.studio) params.set('studio', filters.studio);
    if (filters.letter) params.set('letter', filters.letter);
    if (filters.format) params.set('format', filters.format);
    if (filters.season) params.set('season', filters.season);
    if (filters.year) params.set('year', filters.year);
    if (filters.lang) params.set('lang', filters.lang);
    if (filters.sort) params.set('sort', filters.sort);
    if (filters.page) params.set('page', String(filters.page));
    return this.request('GET', `/api/v1/anime/archive?${params.toString()}`);
  }

  public getAnimeCalendar(weekOffset = 0): Promise<IAnimeCalendarResponse> {
    return this.request('GET', `/api/v1/anime/calendar?week_offset=${encodeURIComponent(String(weekOffset))}`);
  }

  public searchAnime(query: string): Promise<{ ok: true; query: string; results: IAnimeItem[] }> {
    return this.request('GET', `/api/v1/anime/search?q=${encodeURIComponent(query)}`);
  }

  public getAnimeDetail(slug: string): Promise<{
    ok: true;
    anime: IAnimeDetail;
    relations: IAnimeRelation[];
    debug_keys: string[];
  }> {
    return this.request('GET', `/api/v1/anime/detail?slug=${encodeURIComponent(slug)}`);
  }

  public getAnimeEpisodes(slug: string): Promise<{ ok: true; slug: string; episodes: IAnimeEpisode[] }> {
    return this.request('GET', `/api/v1/anime/episodes?slug=${encodeURIComponent(slug)}`);
  }

  public getAnimeStream(slug: string, episode: number, lang = 'SUB_ITA'): Promise<IAnimeStreamPlayback> {
    const params = new URLSearchParams({
      slug,
      episode: String(episode),
      lang,
    });
    return this.request('GET', `/api/v1/anime/stream?${params.toString()}`);
  }

  /* --- Film & Serie TV (StreamingCommunity) --- */
  public resolveScDomain(force = true): Promise<{ ok: true; domain: string; candidates: string[] }> {
    return this.request('GET', `/api/v1/sc/domain?force=${force ? '1' : '0'}`);
  }

  public getScHome(): Promise<{ ok: true; domain: string; sliders: IMovieTvSlider[] }> {
    return this.request('GET', '/api/v1/sc/home');
  }

  public getScFilters(force = false): Promise<IMovieTvFiltersResponse> {
    return this.request('GET', `/api/v1/sc/filters${force ? '?force=1' : ''}`);
  }

  public getScArchive(filters: {
    query?: string;
    type?: string;
    genre?: string;
    country?: string;
    year?: string;
    score?: string;
    service?: string;
    sort?: string;
    page?: number;
    limit?: number;
  }): Promise<IMovieTvArchiveResponse> {
    const params = new URLSearchParams();
    if (filters.query) params.set('q', filters.query);
    if (filters.type) params.set('type', filters.type);
    if (filters.genre) params.set('genre', filters.genre);
    if (filters.country) params.set('country', filters.country);
    if (filters.year) params.set('year', filters.year);
    if (filters.score) params.set('score', filters.score);
    if (filters.service) params.set('service', filters.service);
    if (filters.sort) params.set('sort', filters.sort);
    if (filters.page) params.set('page', String(filters.page));
    if (filters.limit) params.set('limit', String(filters.limit));
    return this.request('GET', `/api/v1/sc/archive?${params.toString()}`);
  }

  public getScUpcoming(): Promise<{ ok: true; domain: string; titles: IMovieTvTitle[] }> {
    return this.request('GET', '/api/v1/sc/upcoming');
  }

  public searchSc(query: string): Promise<{ ok: true; domain: string; query: string; total: number; titles: IMovieTvTitle[] }> {
    return this.request('GET', `/api/v1/sc/search?q=${encodeURIComponent(query)}`);
  }

  public getScTitleDetail(titleId: number, slug: string, season?: number): Promise<{
    ok: true;
    domain: string;
    title: IMovieTvTitleDetail;
  }> {
    const params = new URLSearchParams({ title_id: String(titleId), slug });
    if (season !== undefined) params.set('season', String(season));
    return this.request('GET', `/api/v1/sc/title?${params.toString()}`);
  }

  public getScStream(titleId: number, episodeId?: number): Promise<IMovieTvStreamPlayback> {
    const params = new URLSearchParams({ title_id: String(titleId) });
    if (episodeId !== undefined) params.set('episode_id', String(episodeId));
    return this.request('GET', `/api/v1/sc/stream?${params.toString()}`);
  }

  /* --- Bookmarks --- */
  public getBookmarks(forceTwitch = false): Promise<IBookmarksResponse> {
    return this.request('GET', `/api/v1/bookmarks${forceTwitch ? '?force_twitch=1' : ''}`);
  }

  public upsertBookmark(payload: Partial<IBookmarkItem> & { source: ScenaSource; media_id: string }): Promise<{ ok: true; item: IBookmarkItem }> {
    return this.request('POST', '/api/v1/bookmarks', payload);
  }

  public deleteBookmark(id: string): Promise<IBookmarksResponse & { removed: boolean; id: string }> {
    return this.request('POST', '/api/v1/bookmarks/remove', { id });
  }

  public toggleBookmarkPin(id: string, pinned?: boolean): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/pin', {
      id,
      ...(typeof pinned === 'boolean' ? { pinned } : {}),
    });
  }

  public checkBookmarksNow(): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/check', {});
  }

  public markBookmarkSeen(id: string): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/mark-seen', { id });
  }

  public updateBookmarkWatched(
    id: string,
    delta = 1,
    markAll = false,
    reset = false,
    season?: number
  ): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/watched', {
      id,
      delta,
      mark_all: markAll,
      reset,
      ...(typeof season === 'number' ? { season } : {}),
    });
  }

  public updateBookmarkProgress(
    payload: {
      id: string;
      progress_sec: number;
      duration_sec: number;
      season_number?: number | null;
      episode_number?: number | null;
      episode_id?: number | null;
      completed?: boolean;
      force?: boolean;
    },
    useKeepalive = false
  ): Promise<IBookmarksResponse & { updated?: boolean }> {
    if (useKeepalive && this.isConfigured()) {
      return fetch(`${this.baseUrl}/api/v1/bookmarks/progress`, {
        method: 'POST',
        keepalive: true,
        headers: { 'Content-Type': 'application/json', 'X-Scena-Token': this.token },
        body: JSON.stringify(payload),
      })
        .then((r) => r.json())
        .catch(() => ({ ok: true, items: [], new_releases_count: 0, last_check_ts: 0, checking: false }));
    }
    return this.request('POST', '/api/v1/bookmarks/progress', payload);
  }

  public setBookmarkWatchedState(id: string, watchedState: 'in_progress' | 'watched'): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/watched-state', { id, watched_state: watchedState });
  }

  public reorderPinnedBookmark(id: string, direction: 'up' | 'down'): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/reorder', { id, direction });
  }

  /* --- Skip Segments (SponsorBlock / AniSkip / IntroDB) --- */
  public getSkipSegments(params: {
    source: string;
    mediaId: string;
    title?: string;
    season?: number;
    episode?: number;
    duration?: number;
  }): Promise<ISkipSegmentsResponse> {
    const qs = new URLSearchParams({
      source: params.source,
      media_id: params.mediaId,
    });
    if (params.title) qs.set('title', params.title);
    if (params.season !== undefined) qs.set('season', String(params.season));
    if (params.episode !== undefined) qs.set('episode', String(params.episode));
    if (params.duration !== undefined) qs.set('duration', String(params.duration));
    return this.request('GET', `/api/v1/skip-segments?${qs.toString()}`);
  }

  /* --- WatchParty --- */
  public getWatchPartyState(): Promise<IWatchPartyState> {
    return this.request('GET', '/api/v1/watchparty/state');
  }

  public createWatchPartyRoom(nickname: string, roomMode: 'open' | 'private' = 'open'): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/create', { nickname, room_mode: roomMode });
  }

  public approveWatchPartyKnock(knockId: string): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/knock/approve', { knock_id: knockId });
  }

  public rejectWatchPartyKnock(knockId: string): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/knock/reject', { knock_id: knockId });
  }

  public regenerateWatchPartyShortCode(): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/short-code/regenerate', {});
  }

  public joinWatchPartyRoom(invite: string, nickname: string): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/join', { invite, nickname });
  }

  public leaveWatchPartyRoom(): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/leave', {});
  }

  public reconnectWatchParty(): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/reconnect', {});
  }

  public requestWatchPartySync(): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/req-sync', {});
  }

  public sendWatchPartyMedia(payload: {
    source: ScenaSource;
    media_id: string;
    title: string;
    pos_ms: number;
    paused: boolean;
    extra?: Record<string, unknown>;
  }): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/media', payload);
  }

  public sendWatchPartyControl(payload: {
    action: 'play' | 'pause' | 'seek' | 'sync';
    pos_ms: number;
    paused: boolean;
  }): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/control', payload);
  }

  public sendWatchPartyChat(text: string): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/chat', { text });
  }

  public subscribeWatchPartyEvents(onMessage: (msg: IWatchPartySseMessage) => void): () => void {
    if (!this.isConfigured()) return () => { };
    const url = `${this.baseUrl}/api/v1/watchparty/events?token=${encodeURIComponent(this.token)}`;
    const es = new EventSource(url);

    const handle = (ev: MessageEvent) => {
      try {
        const parsed = JSON.parse(ev.data) as IWatchPartySseMessage;
        onMessage(parsed);
      } catch {
        // Ignora frame SSE non JSON
      }
    };

    es.addEventListener('state', handle);
    es.addEventListener('wp', handle);

    return () => {
      es.close();
    };
  }

  /* --- Cronologia visualizzazioni per app --- */
  public getWatchHistory(source = '', limit = 250): Promise<IWatchHistoryResponse> {
    const params = new URLSearchParams();
    if (source) params.set('source', source);
    if (limit) params.set('limit', String(limit));
    const qs = params.toString();
    return this.request('GET', `/api/v1/history${qs ? `?${qs}` : ''}`);
  }

  public recordWatchHistory(payload: Partial<IWatchHistoryItem> & { source: ScenaSource; media_id: string }): Promise<{
    ok: true;
    recorded: boolean;
    disabled?: boolean;
    item?: IWatchHistoryItem;
  }> {
    return this.request('POST', '/api/v1/history/record', payload);
  }

  public removeWatchHistoryItem(entryId: string): Promise<{ ok: true; removed: boolean; counts: Record<string, number> }> {
    return this.request('DELETE', `/api/v1/history/${encodeURIComponent(entryId)}`);
  }

  public clearWatchHistory(source = ''): Promise<{ ok: true; cleared: number; source: string; counts: Record<string, number> }> {
    return this.request('POST', '/api/v1/history/clear', { source });
  }

  /* --- Global Cast --- */
  public getCastStatus(): Promise<{ ok: true; lan_ip: string; relay_port: number; session: ICastSession | null; prepared: boolean; provider_state?: ICastState | null }> {
    return this.request('GET', '/api/v1/cast/status');
  }

  public discoverCastDevices(provider?: CastProviderId): Promise<{ ok: true; lan_ip: string; devices: ICastDevice[]; active_session: ICastSession | null }> {
    return this.request('GET', provider ? `/api/v1/cast/devices?provider=${provider}` : '/api/v1/cast/devices');
  }

  public getCastProviders(): Promise<ICastProvidersResponse> {
    return this.request('GET', '/api/v1/cast/providers');
  }

  public castControl(
    action: 'play' | 'pause' | 'seek' | 'volume' | 'mute' | 'unmute',
    opts: { position_sec?: number; value?: number } = {}
  ): Promise<{ ok: true; handled: boolean; message?: string }> {
    return this.request('POST', '/api/v1/cast/control', { action, ...opts });
  }

  public addDlnaDevice(ip: string, name = ''): Promise<{ ok: true; device: ICastDevice; devices: ICastDevice[] }> {
    return this.request('POST', '/api/v1/cast/dlna/manual', { ip, name });
  }

  public testDlnaDevice(ip: string): Promise<{ ok: true; name: string; model: string; local_ip: string; transport_state: string; transport_error?: string }> {
    return this.request('POST', '/api/v1/cast/dlna/test', { ip });
  }

  public removeDlnaDevice(ip: string): Promise<{ ok: true; devices: ICastDevice[] }> {
    return this.request('DELETE', `/api/v1/cast/dlna/manual/${encodeURIComponent(ip)}`);
  }

  public getCastDiagnostics(): Promise<{ ok: true; logs: string[]; interfaces: unknown[]; network_pref: string; dlna_state: ICastState }> {
    return this.request('GET', '/api/v1/cast/diagnostics');
  }

  public clearCastDiagnostics(): Promise<{ ok: true }> {
    return this.request('POST', '/api/v1/cast/diagnostics/clear', {});
  }

  public prepareCastStream(media: ICastMediaPayload): Promise<ICastPreparedUrls> {
    return this.request('POST', '/api/v1/cast/prepare', { media });
  }

  public startCast(device: ICastDevice, media: ICastMediaPayload): Promise<{ ok: true; session: ICastSession }> {
    return this.request('POST', '/api/v1/cast/start', { device, media });
  }

  public stopCast(): Promise<{ ok: true; session: null }> {
    return this.request('POST', '/api/v1/cast/stop', {});
  }

  public addManualCastDevice(name: string, ip: string, port = 5555): Promise<{ ok: true; device: ICastDevice; devices: ICastDevice[] }> {
    return this.request('POST', '/api/v1/cast/manual', { name, ip, port });
  }

  public removeManualCastDevice(ip: string): Promise<{ ok: true; devices: ICastDevice[] }> {
    return this.request('DELETE', `/api/v1/cast/manual/${encodeURIComponent(ip)}`);
  }

  /* --- Store & Moduli --- */
  public getStoreOverview(opts: { refresh?: boolean; markSeen?: boolean } = {}): Promise<IStoreOverview> {
    const params = new URLSearchParams();
    if (opts.refresh) params.set('refresh', '1');
    if (opts.markSeen) params.set('mark_seen', '1');
    const qs = params.toString();
    return this.request('GET', `/api/v1/store/overview${qs ? `?${qs}` : ''}`);
  }

  public installStoreModule(moduleId: string): Promise<{ ok: true; overview: IStoreOverview }> {
    return this.request('POST', '/api/v1/store/install', { module_id: moduleId });
  }

  public checkMobileCoreUpdate(platform = 'android', currentVersion = ''): Promise<{
    ok: true;
    status: string;
    currentVersion: string;
    availableVersion?: string;
    releaseName?: string;
    releaseDate?: string;
    releaseNotes?: string;
    downloadUrl?: string;
    assetName?: string;
    assetSize?: number;
    message?: string;
  }> {
    const params = new URLSearchParams({ platform });
    if (currentVersion) params.set('current', currentVersion);
    return this.request('GET', `/api/v1/core-update/check?${params.toString()}`);
  }

  public updateAllStoreModules(): Promise<{
    ok: true;
    updated: string[];
    failed: Array<{ id: string; error: string }>;
    overview: IStoreOverview;
  }> {
    return this.request('POST', '/api/v1/store/update-all', {});
  }

  public uninstallStoreModule(moduleId: string): Promise<{ ok: true; overview: IStoreOverview }> {
    return this.request('POST', '/api/v1/store/uninstall', { module_id: moduleId });
  }

  public installStoreModuleZip(zipPath: string, sigB64 = ''): Promise<{ ok: true; overview: IStoreOverview }> {
    return this.request('POST', '/api/v1/store/install-zip', { zip_path: zipPath, sig_b64: sigB64 });
  }

  public getStoreModuleIconUrl(moduleId: string): string {
    if (!this.isConfigured() || !moduleId) return '';
    return `${this.baseUrl}/api/v1/store/icon?id=${encodeURIComponent(moduleId)}&token=${encodeURIComponent(this.token)}`;
  }

  public getGenericModuleHome(moduleId: string): Promise<{ ok: true; items: Array<Record<string, unknown>> }> {
    return this.request('GET', `/api/v1/modules/${encodeURIComponent(moduleId)}/home`);
  }

  public searchGenericModule(moduleId: string, query: string): Promise<{ ok: true; items: Array<Record<string, unknown>> }> {
    return this.request('GET', `/api/v1/modules/${encodeURIComponent(moduleId)}/search?q=${encodeURIComponent(query)}`);
  }

  public resolveGenericModule(moduleId: string, mediaId: string): Promise<Record<string, unknown>> {
    return this.request('GET', `/api/v1/modules/${encodeURIComponent(moduleId)}/resolve?id=${encodeURIComponent(mediaId)}`);
  }

  /* --- App Manga (Fase 3) --- */
  public getMangaOverview(): Promise<IMangaOverviewResponse> {
    return this.request('GET', '/api/v1/manga/overview');
  }

  public getMangaTrackerScript(url: string): Promise<{ ok: true; script: string; resume_img_index: number; allowed_hosts: string[] }> {
    return this.request('GET', `/api/v1/manga/tracker-script?url=${encodeURIComponent(url)}`);
  }

  public reportMangaEvent(payload: {
    url: string;
    title?: string;
    img_index?: number;
    total_imgs?: number;
    ratio?: number;
    dwell_sec?: number;
    chapter_text?: string;
  }): Promise<{ ok: true; history_recorded: boolean; chapter_marked_read: boolean; highest_updated: boolean; series_id: string; site_series_id: string }> {
    return this.request('POST', '/api/v1/manga/event', payload);
  }

  public trackMangaSeries(payload: {
    url?: string;
    series_id?: string;
    title?: string;
    status?: string;
    tracked?: boolean;
  }): Promise<{ ok: true; series_id: string; tracked: boolean }> {
    return this.request('POST', '/api/v1/manga/library', payload);
  }

  public saveMangaChapterBookmark(payload: {
    url: string;
    title?: string;
    chapter_text?: string;
    img_index?: number;
  }): Promise<{ ok: true; bookmark: IMangaChapterBookmark }> {
    return this.request('POST', '/api/v1/manga/bookmark', payload);
  }

  public removeMangaChapterBookmark(id: string): Promise<{ ok: true; removed: boolean; id: string }> {
    return this.request('POST', '/api/v1/manga/bookmark/delete', { id });
  }

  public getMangaPageStatus(url: string, title = ''): Promise<IMangaPageStatus> {
    return this.request('GET', `/api/v1/manga/page-status?url=${encodeURIComponent(url)}&title=${encodeURIComponent(title)}`);
  }

  public removeMangaChapterBookmarkByUrl(url: string): Promise<{ ok: true; removed: boolean; id: string }> {
    return this.request('POST', '/api/v1/manga/bookmark/delete', { url });
  }

  public searchMangaCanonicalMetadata(query: string): Promise<{ ok: true; query: string; results: IMangaMetadataMatch[] }> {
    return this.request('GET', `/api/v1/manga/metadata/search?q=${encodeURIComponent(query)}`);
  }

  public linkMangaSiteSeries(siteSeriesId: string, canonical: IMangaMetadataMatch): Promise<{ ok: true }> {
    return this.request('POST', '/api/v1/manga/link', { site_series_id: siteSeriesId, canonical });
  }

  public clearMangaHistory(): Promise<{ ok: true; cleared: number }> {
    return this.request('POST', '/api/v1/manga/history/clear', {});
  }

  public removeMangaHistoryItem(url: string): Promise<{ ok: true; removed: boolean }> {
    return this.request('POST', '/api/v1/manga/history/delete', { url });
  }

  public checkMangaNewChapters(seriesId = '', scope: 'all' | 'it' | 'global' = 'all'): Promise<{ ok: true; busy?: boolean; checked: number; updated: number; new_chapters_count: number; overview: IMangaOverviewResponse }> {
    return this.request('POST', '/api/v1/manga/check-releases', { series_id: seriesId, scope });
  }

  public setMangaSeriesProgress(seriesId: string, chapter: string | number): Promise<{ ok: true; series_id: string; chapter_text: string; overview: IMangaOverviewResponse }> {
    return this.request('POST', '/api/v1/manga/series/progress', { series_id: seriesId, chapter: String(chapter) });
  }

  public markMangaSeriesRead(seriesId: string): Promise<{ ok: true; series_id: string; overview: IMangaOverviewResponse }> {
    return this.request('POST', '/api/v1/manga/series/mark-read', { series_id: seriesId });
  }

  public confirmMangaUpdatesMatch(payload: { series_id: string; mu_id: string; title?: string; cover_url?: string }): Promise<{ ok: true; overview: IMangaOverviewResponse }> {
    return this.request('POST', '/api/v1/manga/series/confirm-mu', payload);
  }

  public setMangaSeriesStatus(payload: {
    series_id: string;
    publication_status?: 'ongoing' | 'completed' | 'hiatus' | 'unknown';
    preferred_lang?: 'auto' | 'all' | 'it' | 'en';
    notify_enabled?: boolean;
  }): Promise<{ ok: true; series_id: string }> {
    return this.request('POST', '/api/v1/manga/series/status', payload);
  }
}

export const scenaClient = new ScenaApiClient();