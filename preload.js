const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("earthExplorer", {
  backendStatus: () => ipcRenderer.invoke("backend:status"),
  geocode: (query) => ipcRenderer.invoke("backend:geocode", query),
  models: () => ipcRenderer.invoke("backend:models"),
  saveServer: (original, server) => ipcRenderer.invoke("backend:saveServer", original, server),
  removeServer: (name) => ipcRenderer.invoke("backend:removeServer", name),
  useModel: (name) => ipcRenderer.invoke("backend:useModel", name),
  chat: (model, messages) => ipcRenderer.invoke("backend:chat", model, messages),
  quit: () => ipcRenderer.invoke("app:quit"),
});
