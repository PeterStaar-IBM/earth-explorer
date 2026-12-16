const { contextBridge, ipcRenderer } = require("electron");

let chats = 0;

contextBridge.exposeInMainWorld("earthExplorer", {
  backendStatus: () => ipcRenderer.invoke("backend:status"),
  geocode: (query) => ipcRenderer.invoke("backend:geocode", query),
  models: () => ipcRenderer.invoke("backend:models"),
  saveServer: (original, server) => ipcRenderer.invoke("backend:saveServer", original, server),
  removeServer: (name) => ipcRenderer.invoke("backend:removeServer", name),
  setThinking: (name, level) => ipcRenderer.invoke("backend:setThinking", name, level),
  useModel: (name) => ipcRenderer.invoke("backend:useModel", name),
  // Calls onEvent while the reply is being written. The result has the full reply.
  chat: async (model, messages, onEvent) => {
    const id = (chats += 1);
    const listener = (_event, eventId, data) => {
      if (eventId === id) {
        onEvent(data);
      }
    };
    ipcRenderer.on("chat-event", listener);
    try {
      return await ipcRenderer.invoke("backend:chat", id, model, messages);
    } finally {
      ipcRenderer.removeListener("chat-event", listener);
    }
  },
  stopChat: () => ipcRenderer.invoke("backend:stopChat"),
  quit: () => ipcRenderer.invoke("app:quit"),
});
