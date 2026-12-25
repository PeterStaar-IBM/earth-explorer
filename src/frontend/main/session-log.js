// The log of one session. The backend writes the file and its index (sessions.py); this sends it the entries of
// one session in the order in which they happened, one after the other.
const { randomUUID } = require("node:crypto");

// With a file, new entries are added to that saved session.
function createSessionLog(backend, { id, file = null, now = () => new Date() } = {}) {
  let current = file;
  // The writes of this session, in order. A write that fails doesn't stop the next one.
  let queue = Promise.resolve();

  function enqueue(send) {
    const result = queue.then(send);
    queue = result.catch(() => {});
    return result;
  }

  // The time is when it happened, not when the backend gets it.
  function stamped(entry) {
    if (entry === null || typeof entry !== "object" || typeof entry.type !== "string") {
      throw new Error("This log entry is not valid.");
    }
    return { time: now().toISOString(), ...entry };
  }

  // Sends again once if the backend could not be reached. The request ID makes sure that it is written once.
  async function send(body) {
    try {
      return await backend.appendSession(body);
    } catch (error) {
      if (!(error instanceof TypeError)) {
        throw error;
      }
      return backend.appendSession(body);
    }
  }

  // A buffer is data that is already compressed. Returns the name of the log.
  async function write(entry, data) {
    const body = { id, file, entry: stamped(entry), request_id: randomUUID() };
    if (Buffer.isBuffer(data)) {
      body.data_gzip = data.toString("base64");
    } else if (data !== undefined && data !== null) {
      body.data = data;
    }
    const saved = await enqueue(() => send(body));
    current = saved.file;
    return current;
  }

  // For what happens by itself at the start: on its own, it doesn't create a file.
  async function hold(entry) {
    const held = stamped(entry);
    await enqueue(() => backend.holdSession(id, file, held));
  }

  return {
    write,
    hold,
    // The backend forgets the entries that wait for a file. The file remains.
    close: () => enqueue(() => backend.closeSession(id)),
    // Waits until everything that was sent so far is written.
    settled: () => queue,
    get file() {
      return current;
    },
  };
}

module.exports = { createSessionLog };
