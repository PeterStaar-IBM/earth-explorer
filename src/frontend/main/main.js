const { app, BrowserWindow, ipcMain, protocol, shell } = require("electron");
const { randomUUID } = require("node:crypto");
const { readFile } = require("node:fs/promises");
const { homedir } = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { dataHome, startBackend } = require("./backend-process");
const { createSessionLog } = require("./session-log");
const { createPendingWrites } = require("./pending-writes");
const { createSessionRecorder } = require("./session-recorder");
const { ORIGIN: viewerOrigin, handleViewerProtocol, registerViewerScheme } = require("./viewer-protocol");

registerViewerScheme(protocol);

// The repository: this file is in src/frontend/main/.
const root = path.resolve(__dirname, "..", "..", "..");
const page = path.join(root, "src", "frontend", "renderer", "index.html");
const pageUrl = pathToFileURL(page).href;
const home = dataHome(root);
// The sessions in use, by ID. Several can have an answer in progress at the same time.
const sessions = new Map();
// The last writes of closed sessions, also of windows that are gone: the quit waits for them.
const pendingWrites = createPendingWrites();
// The latest system prompt and tools, for the start of each new session's log.
let lastSystem = null;
const attributionLinks = new Set([
  "https://www.openstreetmap.org/copyright",
  "https://cesium.com/",
]);

// The pages about a single search result.
const sourceLink = /^https:\/\/www\.(?:openstreetmap\.org\/(?:node|way|relation)\/\d+|wikidata\.org\/wiki\/Q\d+)$/;

// Saves what there is of an answer right away, because the app may be closing.
function stopAnswer(session) {
  session.answer?.finish("stopped");
  session.answer = null;
  session.controller?.abort(new Error("The reply was stopped."));
  session.controller = null;
}

// Stops and forgets the sessions of one window, or of all windows. Their files remain.
// Returns when what they had to write is written.
function closeSessions(page = null) {
  const writes = [];
  for (const [id, session] of sessions) {
    if (!page || session.page === page) {
      stopAnswer(session);
      writes.push(session.log.close().catch(() => {}));
      sessions.delete(id);
    }
  }
  return pendingWrites.track(Promise.all(writes));
}

// Continues the saved session in the file, or starts a new one.
function openSession(backend, page, id, file = null) {
  const log = createSessionLog(backend, { id, file });
  const session = { page, log, recorder: createSessionRecorder(log), answer: null, controller: null };
  if (!file && lastSystem) {
    session.recorder.prepare({ ...lastSystem, time: new Date().toISOString() });
  }
  sessions.set(id, session);
}

function findSession(id, page) {
  const session = sessions.get(id);
  if (session?.page !== page) {
    throw new Error("This session is not open.");
  }
  return session;
}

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
  handle("backend:geocode", ([id, query], page) => {
    if (typeof query !== "string" || !query.trim() || Array.from(query.trim()).length > 200) {
      throw new Error("Enter a place name between 1 and 200 characters.");
    }
    return backend.geocode(query.trim(), findSession(id, page).recorder.trace);
  });
  for (const method of ["models", "saveServer", "removeServer", "useModel", "setThinking", "services", "saveService", "tools", "saveTool", "assetMarkers", "assetRows", "createAsset", "editAsset", "copyAsset", "viewDocument", "thumbnail", "picture", "tableRows", "documentTable", "jobs", "job", "jobItems", "changeJob", "collections", "collectionMembers", "changeCollection"]) {
    handle(`backend:${method}`, (args) => backend[method](...args));
  }
  handle("backend:chat", async ([chatId, id, model, messages, screen], page) => {
    const session = findSession(id, page);
    stopAnswer(session);
    const answer = session.recorder.startAnswer(model);
    const controller = new AbortController();
    Object.assign(session, { answer, controller });
    const send = (event) => {
      if (!page.isDestroyed()) {
        page.send("chat-event", chatId, event);
      }
    };
    try {
      const result = await backend.chat(model, messages, (event) => {
        answer.add(event);
        send(event);
      }, (entry) => {
        answer.trace(entry);
        // The window only shows which service is busy. The details are in the log.
        if (entry.type === "api_request" || entry.type === "api_response") {
          send({ service: { name: entry.service, waiting: entry.type === "api_request" } });
        }
      }, controller.signal, screen);
      answer.finish("complete");
      return result;
    } catch (error) {
      answer.finish("failed", error.message);
      throw error;
    }
  });
  handle("backend:stopChat", ([id], page) => stopAnswer(findSession(id, page)));
  handle("backend:prepare", ([id, name], page) => {
    const session = findSession(id, page);
    return backend.prepare(name, (entry) => {
      if (entry.type === "system") {
        lastSystem = entry;
      }
      session.answer?.flush();
      session.recorder.prepare(entry);
    });
  });
  handle("session:new", (_args, page) => {
    const id = randomUUID();
    openSession(backend, page, id);
    return id;
  });
  handle("session:open", async ([file], page) => {
    const entries = await backend.readSession(file);
    const id = entries[0]?.id ?? file;
    if (!sessions.has(id)) {
      openSession(backend, page, id, file);
    }
    return { id, entries };
  });
  handle("session:log", ([id, entry, data], page) => {
    const { log, answer } = findSession(id, page);
    answer?.flush();
    return log.write(entry, data);
  });
  handle("session:hold", ([id, entry], page) => findSession(id, page).log.hold(entry));
  handle("session:list", ([cursor]) => backend.sessions(cursor));
  // The backend adds the sessions that use each asset.
  handle("assets:list", ([cursor, collection]) => backend.assets(cursor, collection));
  handle("assets:byReference", ([reference]) => backend.byReference(reference, "structured"));
  handle("library:byReference", ([reference]) => backend.byReference(reference, "unstructured"));
  handle("assets:delete", ([id, version]) => backend.deleteAsset(id, version));
  handle("library:list", ([cursor, collection, query, model, pipeline]) =>
    backend.library(cursor, collection, query, model, pipeline));
  handle("library:vlmModels", () => backend.vlmModels());
  handle("library:add", ([url]) => backend.addDocument(url));
  handle("library:delete", ([id, version]) => backend.deleteDocument(id, version));
  // The DocLang viewer in the Library goes to a page, or to a table or a picture of the document and selects it, as a
  // click on it does. The viewer takes no message for that, so its own goToPage() or revealElement() runs in its
  // frame: only a whole number and one of two names go in. The Nth <table> or <picture> of the markup is table or
  // picture N, as read_document numbers them.
  const viewerFrame = (contents) => {
    const frame = contents.mainFrame.framesInSubtree.find((each) => each.url.startsWith("doclang-viewer://viewer/"));
    if (!frame) {
      throw new Error("No document is open.");
    }
    return frame;
  };
  handle("viewer:goToPage", async ([page], contents) => {
    if (!Number.isInteger(page) || page < 1) {
      throw new Error("Give a page number.");
    }
    return viewerFrame(contents).executeJavaScript(`typeof goToPage === "function" && state ? (goToPage(${page}), true) : false`);
  });
  handle("viewer:reveal", async ([kind, number], contents) => {
    if (!["table", "picture"].includes(kind) || !Number.isInteger(number) || number < 1) {
      throw new Error("Give a table or a picture by its number.");
    }
    return viewerFrame(contents).executeJavaScript(`(() => {
      if (typeof revealElement !== "function" || !state?.docRoot) return false;
      const element = state.docRoot.getElementsByTagNameNS("*", "${kind}")[${number - 1}];
      if (!element) return false;
      revealElement(element);
      return true;
    })()`);
  });
  handle("library:metadata", ([document, set, remove]) => backend.editMetadata(document, set, remove));
  // Files and folders: the backend resolves and checks each path itself.
  handle("library:addFiles", ([body]) => {
    if (!body || typeof body !== "object" || Array.isArray(body)) {
      throw new Error("Give the files and folders to add.");
    }
    return backend.addFiles(body);
  });
  // /library delete (with check: only what the confirmation shows) and /library reconvert.
  const documentsIn = (body) => {
    if (!body || typeof body !== "object" || Array.isArray(body)) {
      throw new Error("Give the documents.");
    }
    return body;
  };
  handle("library:deleteDocuments", ([body]) => backend.deleteDocuments(documentsIn(body)));
  handle("library:reconvert", ([body]) => backend.reconvert(documentsIn(body)));
  // The chat shows paths in the home folder as ~/….
  handle("app:homeFolder", () => homedir());
  handle("session:data", ([file, name]) => backend.sessionData(file, name));
  handle("session:show", ([file, name]) => backend.showSessionData(file, name));
  handle("session:read", ([file]) => backend.readSession(file));
  // Quitting also stops the backend, through the before-quit handler.
  handle("app:quit", () => {
    setImmediate(() => app.quit());
  });
}

function createWindow(backend) {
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

  const contents = win.webContents;
  win.on("closed", () => closeSessions(contents));

  function openLink(url) {
    if (attributionLinks.has(url) || sourceLink.test(url)) {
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
    openLink(url);
  });
  // The only frame is the DocLang viewer in the Library. It may load itself, and go nowhere else.
  win.webContents.on("will-frame-navigate", (event) => {
    if (!event.isMainFrame && !event.url.startsWith(`${viewerOrigin}/`)) {
      event.preventDefault();
    }
  });
  // Links in tables open in a new window, which becomes the default browser. They can be any web page,
  // such as the listing of a property, because they only open when they are clicked.
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\/[^\s]+$/.test(url)) {
      shell.openExternal(url).catch((error) => console.error(error.message));
    }
    return { action: "deny" };
  });
  win.loadFile(page).catch((error) => console.error(error.message));
}

app.whenReady().then(() => {
  handleViewerProtocol(protocol, (file) => readFile(file));
  const backend = startBackend(root, home);
  registerHandlers(backend);
  // What the sessions still have to write goes to the backend before it stops, or for at most 3 seconds:
  // also the writes of a window that closed just before, which is how the app quits on Linux and Windows.
  let quitting = false;
  app.on("before-quit", (event) => {
    if (quitting) {
      return;
    }
    quitting = true;
    event.preventDefault();
    closeSessions();
    pendingWrites.settled(3000).then((all) => {
      if (!all) {
        console.error("Some session entries were not written before the backend stopped.");
      }
    }).finally(() => {
      backend.stop();
      // On the next turn: when the backend is gone, the writes fail at once, and a quit that starts while the
      // cancelled one is still ending closes the window but never finishes.
      setImmediate(() => app.quit());
    });
  });
  createWindow(backend);

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow(backend);
    }
  });
});

// launch.sh asks a running app to close with SIGTERM: it quits as with /bye, so that its sessions are complete.
process.on("SIGTERM", () => app.quit());

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
