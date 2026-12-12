const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('scena', {
  getBackendInfo: () => ipcRenderer.invoke('scena:get-backend-info'),
  onStartupStatus: (callback) => {
    const listener = (_ev, payload) => callback(payload);
    ipcRenderer.on('scena:startup-status', listener);
    return () => ipcRenderer.removeListener('scena:startup-status', listener);
  },
  onNavCommand: (callback) => {
    const listener = (_ev, cmd) => callback(cmd);
    ipcRenderer.on('scena:nav-command', listener);
    return () => ipcRenderer.removeListener('scena:nav-command', listener);
  },
  youtube: {
    getRecommendedHome: (tab, continuation) => ipcRenderer.invoke('scena:yt-recommended-home', tab, continuation),
    getHome: (tab) => ipcRenderer.invoke('scena:yt-home', tab),
    search: (query, tab) => ipcRenderer.invoke('scena:yt-search', query, tab),
    getChannel: (channelId, tab) => ipcRenderer.invoke('scena:yt-channel', channelId, tab),
    getSubscriptionsFeed: (tab, force) => ipcRenderer.invoke('scena:yt-subs-feed', tab, force),
    getState: () => ipcRenderer.invoke('scena:yt-state'),
    getAuthStatus: () => ipcRenderer.invoke('scena:yt-auth-status'),
    startDeviceAuth: () => ipcRenderer.invoke('scena:yt-auth-start'),
    pollDeviceAuth: () => ipcRenderer.invoke('scena:yt-auth-poll'),
    loginWithToken: (rawToken) => ipcRenderer.invoke('scena:yt-auth-login-token', rawToken),
    logoutAuth: () => ipcRenderer.invoke('scena:yt-auth-logout'),
    syncAccountSubscriptions: () => ipcRenderer.invoke('scena:yt-sync-subs'),
    testConnection: () => ipcRenderer.invoke('scena:yt-test-connection'),
    getDiagnostics: () => ipcRenderer.invoke('scena:yt-diagnostics'),
    clearDiagnostics: () => ipcRenderer.invoke('scena:yt-diagnostics-clear'),
    getVideoEngagement: (videoId) => ipcRenderer.invoke('scena:yt-video-engagement', videoId),
    rateVideo: (videoId, rating) => ipcRenderer.invoke('scena:yt-rate-video', videoId, rating),
    getVideoComments: (videoId) => ipcRenderer.invoke('scena:yt-comments', videoId),
    postVideoComment: (videoId, text) => ipcRenderer.invoke('scena:yt-post-comment', videoId, text),
    getCommentReplies: (videoId, commentId, continuation) =>
      ipcRenderer.invoke('scena:yt-comment-replies', videoId, commentId, continuation),
    replyToComment: (videoId, commentId, replyParams, text) =>
      ipcRenderer.invoke('scena:yt-reply-comment', videoId, commentId, replyParams, text),
    likeComment: (videoId, commentId, likeAction, liked) =>
      ipcRenderer.invoke('scena:yt-like-comment', videoId, commentId, likeAction, liked),
    deleteComment: (videoId, commentId, deleteAction, parentCommentId) =>
      ipcRenderer.invoke('scena:yt-delete-comment', videoId, commentId, deleteAction, parentCommentId),
    getDownloadOptions: (videoId) => ipcRenderer.invoke('scena:yt-download-options', videoId),
    startDownload: (opts) => ipcRenderer.invoke('scena:yt-download-start', opts),
    cancelDownload: (downloadId) => ipcRenderer.invoke('scena:yt-download-cancel', downloadId),
    onDownloadProgress: (callback) => {
      const listener = (_ev, payload) => callback(payload);
      ipcRenderer.on('scena:yt-download-progress', listener);
      return () => ipcRenderer.removeListener('scena:yt-download-progress', listener);
    },
    reportPlayback: (videoId, posSec) => ipcRenderer.invoke('scena:yt-report-playback', videoId, posSec),
    openPipWindow: (opts) => ipcRenderer.invoke('scena:open-yt-pip', opts),
    closePipWindow: (opts) => ipcRenderer.invoke('scena:close-yt-pip', opts || {}),
    onPipClosed: (callback) => {
      const listener = (_ev, payload) => callback(payload);
      ipcRenderer.on('scena:yt-pip-closed', listener);
      return () => ipcRenderer.removeListener('scena:yt-pip-closed', listener);
    },
    toggleSubscription: (channel) => ipcRenderer.invoke('scena:yt-toggle-sub', channel),
    createPlaylist: (name) => ipcRenderer.invoke('scena:yt-create-playlist', name),
    deletePlaylist: (id) => ipcRenderer.invoke('scena:yt-delete-playlist', id),
    togglePlaylistVideo: (playlistId, video) =>
      ipcRenderer.invoke('scena:yt-toggle-playlist-video', playlistId, video),
    clearHistory: (videoId) => ipcRenderer.invoke('scena:yt-clear-history', videoId),
    updateSettings: (patch) => ipcRenderer.invoke('scena:yt-update-settings', patch),
    importFromFreeTube: () => ipcRenderer.invoke('scena:yt-import-freetube'),
    getStream: (videoId) => ipcRenderer.invoke('scena:yt-stream', videoId),
  },
  copyText: (text) => ipcRenderer.invoke('scena:copy-text', text),
  openExternal: (url) => ipcRenderer.invoke('scena:open-external', url),
  showItemInFolder: (filePath) => ipcRenderer.invoke('scena:show-item-in-folder', filePath),
  openPath: (filePath) => ipcRenderer.invoke('scena:open-path', filePath),
  setNativeTheme: (theme) => ipcRenderer.invoke('scena:set-theme', theme),
  notifyRendererReady: () => ipcRenderer.invoke('scena:renderer-ready'),
  getNativeWindowHandle: () => ipcRenderer.invoke('scena:get-native-window-handle'),
  onTwitchWebviewActivity: (callback) => {
    const listener = () => callback();
    ipcRenderer.on('scena:twitch-wv-activity', listener);
    return () => ipcRenderer.removeListener('scena:twitch-wv-activity', listener);
  },
  setWindowFullscreen: (fsFlag) => ipcRenderer.invoke('scena:set-window-fullscreen', Boolean(fsFlag)),
  syncMpvOverlay: (state) => ipcRenderer.invoke('scena:mpv-overlay-sync', state),
  onMpvOverlayCommand: (callback) => {
    const listener = (_ev, cmd) => callback(cmd);
    ipcRenderer.on('scena:mpv-overlay-cmd', listener);
    return () => ipcRenderer.removeListener('scena:mpv-overlay-cmd', listener);
  },
  consumeDeepLink: () => ipcRenderer.invoke('scena:consume-deep-link'),
  onDeepLink: (callback) => {
    const listener = (_ev, url) => callback(url);
    ipcRenderer.on('scena:deep-link', listener);
    return () => ipcRenderer.removeListener('scena:deep-link', listener);
  },
  reloadElectronModules: () => ipcRenderer.invoke('scena:reload-electron-modules'),
  pickModuleZip: () => ipcRenderer.invoke('scena:pick-module-zip'),
  pickDownloadDir: () => ipcRenderer.invoke('scena:pick-download-dir'),
  getDefaultDownloadDir: () => ipcRenderer.invoke('scena:get-default-download-dir'),
  setWatchPartyActive: (active) => ipcRenderer.invoke('scena:set-watchparty-active', Boolean(active)),
  getCoreUpdateStatus: () => ipcRenderer.invoke('scena:get-core-update-status'),
  isPortable: () => ipcRenderer.invoke('scena:is-portable'),
  getStartupNotify: () => ipcRenderer.invoke('scena:get-startup-notify'),
  setStartupNotify: (enabled) => ipcRenderer.invoke('scena:set-startup-notify', Boolean(enabled)),
  testEpisodeNotification: (opts) => ipcRenderer.invoke('scena:test-episode-notification', opts),
  checkCoreUpdate: () => ipcRenderer.invoke('scena:check-core-update'),
  downloadCoreUpdate: () => ipcRenderer.invoke('scena:download-core-update'),
  installCoreUpdate: () => ipcRenderer.invoke('scena:install-core-update'),
  onCoreUpdateStatus: (callback) => {
    const listener = (_ev, payload) => callback(payload);
    ipcRenderer.on('scena:core-update-status', listener);
    return () => ipcRenderer.removeListener('scena:core-update-status', listener);
  },
  manga: {
    open: (opts) => ipcRenderer.invoke('scena:manga-open', opts),
    setBounds: (bounds) => ipcRenderer.invoke('scena:manga-bounds', bounds),
    navigate: (opts) => ipcRenderer.invoke('scena:manga-nav', opts),
    close: () => ipcRenderer.invoke('scena:manga-close'),
    clearData: () => ipcRenderer.invoke('scena:manga-clear-data'),
    setFullscreen: (enabled) => ipcRenderer.invoke('scena:manga-fullscreen', Boolean(enabled)),
    onFullscreenChange: (callback) => {
      const listener = (_ev, enabled) => callback(Boolean(enabled));
      ipcRenderer.on('scena:manga-fullscreen-changed', listener);
      return () => ipcRenderer.removeListener('scena:manga-fullscreen-changed', listener);
    },
    onState: (callback) => {
      const listener = (_ev, payload) => callback(payload);
      ipcRenderer.on('scena:manga-state', listener);
      return () => ipcRenderer.removeListener('scena:manga-state', listener);
    },
    onEventAck: (callback) => {
      const listener = (_ev, payload) => callback(payload);
      ipcRenderer.on('scena:manga-event-ack', listener);
      return () => ipcRenderer.removeListener('scena:manga-event-ack', listener);
    },
  },
});

contextBridge.exposeInMainWorld('scenaSpike', {
  getConfig: () => ipcRenderer.invoke('spike:get-config'),
  reportResult: (payload) => ipcRenderer.send('spike:result', payload),
});
