const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('scenaMpvOverlay', {
  sendCommand: (payload) => ipcRenderer.send('scena:mpv-overlay-action', payload),
  onState: (callback) => {
    const listener = (_ev, state) => callback(state);
    ipcRenderer.on('scena:mpv-overlay-state', listener);
    return () => ipcRenderer.removeListener('scena:mpv-overlay-state', listener);
  },
});
