const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("earthExplorer", {
  backendStatus: () => ipcRenderer.invoke("backend:status"),
  geocode: (query) => ipcRenderer.invoke("backend:geocode", query),
});
