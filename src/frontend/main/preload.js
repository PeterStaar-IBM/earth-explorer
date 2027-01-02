const { contextBridge, ipcRenderer, webUtils } = require("electron");

let chats = 0;

contextBridge.exposeInMainWorld("earthExplorer", {
  backendStatus: () => ipcRenderer.invoke("backend:status"),
  geocode: (session, query) => ipcRenderer.invoke("backend:geocode", session, query),
  models: () => ipcRenderer.invoke("backend:models"),
  saveServer: (original, server) => ipcRenderer.invoke("backend:saveServer", original, server),
  removeServer: (name) => ipcRenderer.invoke("backend:removeServer", name),
  setThinking: (name, level) => ipcRenderer.invoke("backend:setThinking", name, level),
  // { contextWindow, maxTokens } of one model: null takes one away.
  setLimits: (name, limits) => ipcRenderer.invoke("backend:setLimits", name, limits),
  setTask: (task, role, model) => ipcRenderer.invoke("backend:setTask", task, role, model),
  settings: () => ipcRenderer.invoke("backend:settings"),
  saveSettings: (settings) => ipcRenderer.invoke("backend:saveSettings", settings),
  useModel: (name) => ipcRenderer.invoke("backend:useModel", name),
  prepare: (session, name, agent) => ipcRenderer.invoke("backend:prepare", session, name, agent),
  chatDestination: (agent, model, earlier) => ipcRenderer.invoke("backend:chatDestination", agent, model, earlier),
  services: () => ipcRenderer.invoke("backend:services"),
  saveService: (id, changes) => ipcRenderer.invoke("backend:saveService", id, changes),
  // agent and model: whose tools these are. Without them, for everybody.
  tools: (agent, model) => ipcRenderer.invoke("backend:tools", agent, model),
  saveTool: (name, enabled, agent, model) => ipcRenderer.invoke("backend:saveTool", name, enabled, agent, model),
  // model: the one of the chat, for what each agent can do now. settings null resets; check: only look at the result.
  agents: (model) => ipcRenderer.invoke("backend:agents", model),
  saveAgent: (id, settings, revision, model, check) => ipcRenderer.invoke("backend:saveAgent", id, settings, revision, model, check),
  addAgent: (settings, revision, model, check) => ipcRenderer.invoke("backend:addAgent", settings, revision, model, check),
  removeAgent: (id, revision, model) => ipcRenderer.invoke("backend:removeAgent", id, revision, model),
  saveDefaultAgent: (id, model) => ipcRenderer.invoke("backend:saveDefaultAgent", id, model),
  // The lists come in pages: without a cursor the first one, else the one after it.
  assets: (cursor, collection) => ipcRenderer.invoke("assets:list", cursor, collection),
  assetByReference: (reference) => ipcRenderer.invoke("assets:byReference", reference),
  deleteAsset: (id, version) => ipcRenderer.invoke("assets:delete", id, version),
  // What the map needs to show datasets, or the rows behind a bar of a chart.
  assetMarkers: (assets, selection) => ipcRenderer.invoke("backend:assetMarkers", assets, selection),
  // One page of a table.
  assetRows: (page) => ipcRenderer.invoke("backend:assetRows", page),
  // Tables that you make and change. Each save is a new version.
  createAsset: (title, columns) => ipcRenderer.invoke("backend:createAsset", title, columns),
  editAsset: (asset, columns, rows) => ipcRenderer.invoke("backend:editAsset", asset, columns, rows),
  copyAsset: (asset) => ipcRenderer.invoke("backend:copyAsset", asset),
  // The library: documents such as web pages, converted with Docling.
  library: (cursor, collection, query, model, pipeline) =>
    ipcRenderer.invoke("library:list", cursor, collection, query, model, pipeline),
  vlmModels: () => ipcRenderer.invoke("library:vlmModels"),
  // Collections of documents and tables. changeCollection takes { action, collection, name, description, topics, ids }.
  collections: (cursor, topic) => ipcRenderer.invoke("backend:collections", cursor, topic),
  collectionMembers: (collection, cursor, kind) => ipcRenderer.invoke("backend:collectionMembers", collection, cursor, kind),
  changeCollection: (body) => ipcRenderer.invoke("backend:changeCollection", body),
  documentByReference: (reference) => ipcRenderer.invoke("library:byReference", reference),
  addDocument: (url) => ipcRenderer.invoke("library:add", url),
  viewDocument: (reference) => ipcRenderer.invoke("backend:viewDocument", reference),
  documentSection: (reference, heading) => ipcRenderer.invoke("backend:documentSection", reference, heading),
  // A small picture of the first page: { image } as a data address, or null.
  thumbnail: (reference) => ipcRenderer.invoke("backend:thumbnail", reference),
  picture: (reference, number) => ipcRenderer.invoke("backend:picture", reference, number),
  materials: (reference) => ipcRenderer.invoke("backend:materials", reference),
  picturePlaces: (reference, number) => ipcRenderer.invoke("backend:picturePlaces", reference, number),
  tableRows: (reference, table) => ipcRenderer.invoke("backend:tableRows", reference, table),
  documentTable: (reference, table, title) => ipcRenderer.invoke("backend:documentTable", reference, table, title),
  deleteDocument: (id, version) => ipcRenderer.invoke("library:delete", id, version),
  // The title and metadata of a document, never its content: { field: value } to set, [field] to remove.
  editMetadata: (document, set, remove) => ipcRenderer.invoke("library:metadata", document, set, remove),
  // Background work: jobs of all kinds, each with an overview that waits for Start.
  jobs: (kind, cursor, hidden, state) => ipcRenderer.invoke("backend:jobs", kind, cursor, hidden, state),
  job: (number) => ipcRenderer.invoke("backend:job", number),
  jobItems: (number, state, cursor) => ipcRenderer.invoke("backend:jobItems", number, state, cursor),
  // action: start (with the revision of the overview), cancel, stop, resume, retry, or hide (the finished jobs).
  // select also needs the selection, such as { docx: false }.
  // accept, reject, undo and reopen decide about results: review is { action_id, revision, changes }.
  // look_again makes a new overview of a job that waits for Start. retry of an analysis job needs the approval that its
  // button shows: { calls, run_revision }.
  changeJob: (action, job, revision, kind, selection, approval, review) =>
    ipcRenderer.invoke("backend:changeJob", action, job, revision, kind, selection, approval, review),
  // What an analysis found, by document; one result with all its values; and a place in a document that says it.
  jobResults: (reference, state, cursor, ordinal) => ipcRenderer.invoke("backend:jobResults", reference, state, cursor, ordinal),
  jobResult: (reference, change) => ipcRenderer.invoke("backend:jobResult", reference, change),
  jobHeadings: (reference, ordinal) => ipcRenderer.invoke("backend:jobHeadings", reference, ordinal),
  jobEvidence: (reference, evidence) => ipcRenderer.invoke("backend:jobEvidence", reference, evidence),
  // The sentences of the document that a job made, with their passages.
  jobWritten: (reference) => ipcRenderer.invoke("backend:jobWritten", reference),
  jobSession: (session) => ipcRenderer.invoke("backend:jobSession", session),
  // Jobs that ask a model about documents: what they can do, and a new one from { request_id, request, session }.
  analysisOperations: () => ipcRenderer.invoke("backend:analysisOperations"),
  prepareAnalysis: (body) => ipcRenderer.invoke("backend:prepareAnalysis", body),
  agentTasks: () => ipcRenderer.invoke("backend:agentTasks"),
  prepareTask: (body) => ipcRenderer.invoke("backend:prepareTask", body),
  // Files and folders for the library: { sources, only, skip, flat, via, again, collection, dry_run, session }.
  addFiles: (body) => ipcRenderer.invoke("library:addFiles", body),
  // { ids, version, check } and { ids, version, via, session }.
  deleteDocuments: (body) => ipcRenderer.invoke("library:deleteDocuments", body),
  reconvert: (body) => ipcRenderer.invoke("library:reconvert", body),
  homeFolder: () => ipcRenderer.invoke("app:homeFolder"),
  // The path of a file that was dropped on the window.
  pathForFile: (file) => webUtils.getPathForFile(file),
  // Calls onEvent while the model works. The result has the new messages. screen: what is open left of the chat.
  // about: { agent, turns, forward }, as in docs/api.md.
  chat: async (session, model, messages, screen, onEvent, about) => {
    const id = (chats += 1);
    const listener = (_event, eventId, data) => {
      if (eventId === id) {
        onEvent(data);
      }
    };
    ipcRenderer.on("chat-event", listener);
    try {
      return await ipcRenderer.invoke("backend:chat", id, session, model, messages, screen, about);
    } finally {
      ipcRenderer.removeListener("chat-event", listener);
    }
  },
  stopChat: (session) => ipcRenderer.invoke("backend:stopChat", session),
  // Large data, such as results on the map, goes in a separate file.
  logEntry: (session, entry, data) => ipcRenderer.invoke("session:log", session, entry, data),
  // For entries that are not worth a file on their own.
  holdEntry: (session, entry) => ipcRenderer.invoke("session:hold", session, entry),
  newSession: () => ipcRenderer.invoke("session:new"),
  openSession: (file) => ipcRenderer.invoke("session:open", file),
  sessions: (cursor) => ipcRenderer.invoke("session:list", cursor),
  session: (file) => ipcRenderer.invoke("session:read", file),
  sessionData: (file, name) => ipcRenderer.invoke("session:data", file, name),
  showSessionData: (file, name) => ipcRenderer.invoke("session:show", file, name),
  quit: () => ipcRenderer.invoke("app:quit"),
});
