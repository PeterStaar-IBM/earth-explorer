const { app, BrowserWindow, ipcMain, shell } = require("electron");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { startBackend } = require("./backend-process");

const page = path.join(__dirname, "index.html");
const pageUrl = pathToFileURL(page).href;
const attributionLinks = new Set([
  "https://www.openstreetmap.org/copyright",
  "https://cesium.com/",
]);

function registerHandlers(backend) {
  // The action receives the arguments, and the page for sending events back.
  function handle(channel, action) {
    ipcMain.handle(channel, async (event, ...args) => {
      if (event.senderFrame !== event.sender.mainFrame || event.senderFrame?.url !== pageUrl) {
        return { error: "This window cannot control Earth Explorer." };
      }
      try {
        return { result: await action(args, event.sender) };
      } catch (error) {
        return { error: error.message };
      }
    });
  }

  handle("backend:status", () => backend.status());
  handle("backend:geocode", ([query]) => {
    if (typeof query !== "string" || !query.trim() || Array.from(query.trim()).length > 200) {
      throw new Error("Enter a place name between 1 and 200 characters.");
    }
    return backend.geocode(query.trim());
  });
  for (const method of ["models", "saveServer", "removeServer", "useModel", "setThinking", "stopChat"]) {
    handle(`backend:${method}`, (args) => backend[method](...args));
  }
  handle("backend:chat", ([id, model, messages], page) =>
    backend.chat(model, messages, (event) => {
      if (!page.isDestroyed()) {
        page.send("chat-event", id, event);
      }
    }));
  // Quitting also stops the backend, through the before-quit handler.
  handle("app:quit", () => {
    setImmediate(() => app.quit());
  });
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1500,
    height: 920,
    minWidth: 800,
    minHeight: 700,
    backgroundColor: "#05070d",
    title: "Earth Explorer",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  function openAttribution(url) {
    if (attributionLinks.has(url)) {
      shell.openExternal(url).catch((error) => console.error(error.message));
    }
  }

  win.webContents.session.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  win.webContents.session.webRequest.onBeforeSendHeaders(
    { urls: ["https://tile.openstreetmap.org/*"] },
    (details, callback) => {
      const requestHeaders = details.requestHeaders;
      requestHeaders["User-Agent"] = `EarthExplorer/${app.getVersion()} (desktop-app)`;
      callback({ requestHeaders });
    }
  );
  win.webContents.on("will-navigate", (event, url) => {
    event.preventDefault();
    openAttribution(url);
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    openAttribution(url);
    return { action: "deny" };
  });
  win.loadFile(page).catch((error) => console.error(error.message));
}

app.whenReady().then(() => {
  const backend = startBackend(__dirname);
  registerHandlers(backend);
  app.once("before-quit", () => backend.stop());
  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
