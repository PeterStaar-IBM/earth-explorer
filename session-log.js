// Saves each session as a file with one JSON entry per line.
const { randomUUID } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { promisify } = require("node:util");
const zlib = require("node:zlib");

const MAX_ENTRY_LENGTH = 1_000_000;
const MAX_SHOWN_LENGTH = 500_000;
const MAX_SUMMARY_LENGTH = 140;
const DATA_FILE = /^\d+\.json\.gz$/;
const SESSION_FILE = /^[\w-]+\.jsonl$/;

// For example: 2026-12-17_06-11-31, in local time.
function fileStamp(date) {
  const pad = (number) => String(number).padStart(2, "0");
  return [
    [date.getFullYear(), pad(date.getMonth() + 1), pad(date.getDate())].join("-"),
    [pad(date.getHours()), pad(date.getMinutes()), pad(date.getSeconds())].join("-"),
  ].join("_");
}

// Large data, such as a raw response or what was on the map, has its own file.
function dataDirectory(file) {
  return file.replace(/\.jsonl$/, ".data");
}

// With a file, new entries are added to that session.
function createSessionLog(directory, { now = () => new Date(), id = randomUUID(), file: existing = null } = {}) {
  let file = existing && path.join(directory, existing);
  let dataFiles = 0;
  // Entries that wait for the first one that is worth a file.
  let held = [];

  // A buffer is already compressed.
  function writeData(data) {
    const content = Buffer.isBuffer(data) ? data : zlib.gzipSync(JSON.stringify(data));
    fs.mkdirSync(dataDirectory(file), { recursive: true, mode: 0o700 });
    for (;;) {
      const name = `${dataFiles += 1}.json.gz`;
      try {
        // A session that continues already has files.
        fs.writeFileSync(path.join(dataDirectory(file), name), content, { flag: "wx", mode: 0o600 });
        return name;
      } catch (error) {
        if (error.code !== "EEXIST") {
          throw error;
        }
      }
    }
  }

  // The file is created with the first entry, so unused sessions leave nothing behind.
  function create() {
    fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
    const started = held.length ? new Date(held[0].time) : now();
    const stamp = fileStamp(started);
    for (let number = 1; ; number += 1) {
      const candidate = path.join(directory, `${stamp}${number > 1 ? `_${number}` : ""}.jsonl`);
      try {
        const header = { time: started.toISOString(), type: "session", id };
        fs.writeFileSync(candidate, `${JSON.stringify(header)}\n`, { flag: "wx", mode: 0o600 });
        return candidate;
      } catch (error) {
        if (error.code !== "EEXIST") {
          throw error;
        }
      }
    }
  }

  // Writes right away, so that the log survives a crash. Returns the file's path.
  function write(entry, data) {
    if (entry === null || typeof entry !== "object" || typeof entry.type !== "string") {
      throw new Error("This log entry is not valid.");
    }
    const line = JSON.stringify({ time: now().toISOString(), ...entry });
    if (line.length > MAX_ENTRY_LENGTH) {
      throw new Error("This log entry is too long.");
    }
    if (!file) {
      file = create();
      fs.appendFileSync(file, held.map((item) => `${JSON.stringify(item)}\n`).join(""));
      held = [];
    }
    const saved = data ? JSON.stringify({ ...JSON.parse(line), data: writeData(data) }) : line;
    fs.appendFileSync(file, `${saved}\n`);
    return file;
  }

  // For what happens by itself at the start: on its own, it doesn't create a file.
  function hold(entry) {
    if (file) {
      write(entry);
    } else {
      held.push({ time: now().toISOString(), ...entry });
    }
  }

  return {
    write,
    hold,
    get file() {
      return file;
    },
  };
}

// Lines that are not valid, for example after a crash, are kept as text.
function parseEntries(text) {
  return text.split("\n").filter(Boolean).map((line) => {
    try {
      const entry = JSON.parse(line);
      if (entry !== null && typeof entry === "object") {
        return entry;
      }
    } catch {
      // Handled below.
    }
    return { type: "unreadable", text: line };
  });
}

// The first question or place, or else the commands that were used.
function summarize(entries) {
  const typed = entries.filter(({ type, text }) => type === "user" && typeof text === "string").map(({ text }) => text.trim());
  const question = typed.find((item) => !item.startsWith("/")) ?? typed.find((item) => /^\/go\s/i.test(item));
  const text = (question ?? typed.join(", ")).replace(/\s+/g, " ");
  return text.length > MAX_SUMMARY_LENGTH ? `${text.slice(0, MAX_SUMMARY_LENGTH - 1)}…` : text || null;
}

// The versions of each asset that the session used, by asset ID.
function usedAssets(entries) {
  const used = {};
  for (const { type, id, version } of entries) {
    if (type === "asset" && !used[id]?.includes(version)) {
      (used[id] ??= []).push(version);
    }
  }
  return used;
}

async function readSession(directory, file) {
  if (typeof file !== "string" || !SESSION_FILE.test(file)) {
    throw new Error("This session is not valid.");
  }
  try {
    return parseEntries(await fs.promises.readFile(path.join(directory, file), "utf8"));
  } catch (error) {
    throw new Error(error.code === "ENOENT" ? "This session no longer exists." : `Could not read ${file}.`);
  }
}

async function readDataText(directory, file, name) {
  if (typeof file !== "string" || !SESSION_FILE.test(file) || typeof name !== "string" || !DATA_FILE.test(name)) {
    throw new Error("This session is not valid.");
  }
  try {
    const content = await fs.promises.readFile(path.join(dataDirectory(path.join(directory, file)), name));
    return (await promisify(zlib.gunzip)(content)).toString();
  } catch {
    throw new Error("Part of this session could not be read.");
  }
}

async function readSessionData(directory, file, name) {
  return JSON.parse(await readDataText(directory, file, name));
}

// Returns the data as text to read: indented if it is JSON, and cut off if it is very long.
async function showSessionData(directory, file, name) {
  let text = await readDataText(directory, file, name);
  try {
    text = JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    // Show other formats as they are.
  }
  return { text: text.slice(0, MAX_SHOWN_LENGTH), length: text.length };
}

// What is known about each file, so that only changed files are read again.
const known = new Map();

async function describeSession(directory, file) {
  const { mtimeMs, size } = await fs.promises.stat(path.join(directory, file));
  const key = path.join(directory, file);
  const version = `${mtimeMs} ${size}`;
  if (known.get(key)?.version !== version) {
    const entries = await readSession(directory, file);
    const started = entries[0]?.time;
    known.set(key, { version, session: Number.isNaN(Date.parse(started)) ? null : {
      file,
      // Sessions from before IDs were added have none.
      id: entries[0].type === "session" ? entries[0].id : null,
      started,
      updated: new Date(mtimeMs).toISOString(),
      summary: summarize(entries),
      assets: usedAssets(entries),
    } });
  }
  return known.get(key).session;
}

// Returns the sessions, latest first.
async function listSessions(directory) {
  let names;
  try {
    names = await fs.promises.readdir(directory);
  } catch (error) {
    if (error.code === "ENOENT") {
      return [];
    }
    throw new Error("Could not read the sessions folder.");
  }
  const sessions = [];
  for (const file of names.filter((name) => SESSION_FILE.test(name))) {
    // Skip a file that can't be read, so that the others still show.
    const session = await describeSession(directory, file).catch(() => null);
    if (session) {
      sessions.push(session);
    }
  }
  return sessions.sort((a, b) => Date.parse(b.started) - Date.parse(a.started) || b.file.localeCompare(a.file));
}

module.exports = { createSessionLog, listSessions, readSession, readSessionData, showSessionData };
