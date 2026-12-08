'use strict';
const {contextBridge, ipcRenderer} = require('electron');
contextBridge.exposeInMainWorld('atlasDesktop', Object.freeze({
  connection: () => ipcRenderer.invoke('atlas:connection'),
  selectFolder: () => ipcRenderer.invoke('atlas:select-folder'),
}));
