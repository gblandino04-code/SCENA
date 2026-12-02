const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('scena', {
  getBackendInfo: () => ipcRenderer.invoke('scena:get-backend-info'),
  onStartupStatus: (callback) => {
    const listener = (_ev, payload) => callback(payload);
    ipcRenderer.on('scena:startup-status', listener);
    return () => ipcRenderer.removeListener('scena:startup-status', listener);
  },
  youtube: {
    getHome: (tab) => ipcRenderer.invoke('scena:yt-home', tab),
    search: (query, tab) => ipcRenderer.invoke('scena:yt-search', query, tab),
    getChannel: (channelId, tab) => ipcRenderer.invoke('scena:yt-channel', channelId, tab),
    getSubscriptionsFeed: (tab, force) => ipcRenderer.invoke('scena:yt-subs-feed', tab, force),
    getState: () => ipcRenderer.invoke('scena:yt-state'),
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
  consumeDeepLink: () => ipcRenderer.invoke('scena:consume-deep-link'),
  onDeepLink: (callback) => {
    const listener = (_ev, url) => callback(url);
    ipcRenderer.on('scena:deep-link', listener);
    return () => ipcRenderer.removeListener('scena:deep-link', listener);
  },
  reloadElectronModules: () => ipcRenderer.invoke('scena:reload-electron-modules'),
  pickModuleZip: () => ipcRenderer.invoke('scena:pick-module-zip'),
  setWatchPartyActive: (active) => ipcRenderer.invoke('scena:set-watchparty-active', Boolean(active)),
  getCoreUpdateStatus: () => ipcRenderer.invoke('scena:get-core-update-status'),
  checkCoreUpdate: () => ipcRenderer.invoke('scena:check-core-update'),
  installCoreUpdate: () => ipcRenderer.invoke('scena:install-core-update'),
  onCoreUpdateStatus: (callback) => {
    const listener = (_ev, payload) => callback(payload);
    ipcRenderer.on('scena:core-update-status', listener);
    return () => ipcRenderer.removeListener('scena:core-update-status', listener);
  },
});

contextBridge.exposeInMainWorld('scenaSpike', {
  getConfig: () => ipcRenderer.invoke('spike:get-config'),
  reportResult: (payload) => ipcRenderer.send('spike:result', payload),
});
