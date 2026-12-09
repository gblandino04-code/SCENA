'use strict';

const { contextBridge, ipcRenderer } = require('electron');

// Bridge isolato e minimo per il WebContentsView dell'App Manga (partition persist:scena-manga).
// Espone SOLO il canale di telemetria lettura (nessun accesso filesystem/IPC SCENA).
contextBridge.exposeInMainWorld('__scenaMangaBridge', {
  reportProgress: (payloadJson) => {
    try {
      ipcRenderer.send('scena:manga-reader-event', String(payloadJson || ''));
    } catch (_) { }
  },
  exitFullscreen: () => {
    try {
      ipcRenderer.send('scena:manga-exit-fullscreen');
    } catch (_) { }
  },
});
