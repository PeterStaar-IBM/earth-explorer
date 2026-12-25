const assert = require("node:assert/strict");
const { test } = require("node:test");

// The size of a file comes from another script of the page.
globalThis.formatSize = (bytes) => `${(bytes / 1e6).toFixed(1)} MB`;
const { groupOf, documentLine } = require("../../src/frontend/renderer/panels/library-panel.js");

test("documents are grouped by the folder of their file, and web pages by themselves", () => {
  assert.deepEqual(groupOf({ origin: { type: "file", path: "/data/GeoArabia/1996/Stewart.pdf" } }),
    { key: "folder:/data/GeoArabia/1996", folder: "/data/GeoArabia/1996" });
  assert.deepEqual(groupOf({ origin: { type: "file", path: "/top.pdf" } }), { key: "folder:/", folder: "/" });
  assert.deepEqual(groupOf({ origin: { type: "web", url: "https://example.org/a" } }), { key: "web", name: "Web pages" });
  assert.deepEqual(groupOf({ origin: { type: "chat" } }), { key: "other", name: "Other documents" });
});

test("the line under a title has the file, the pages and tables that it has, and the size", () => {
  const versions = [{ number: 1, pages: 3, tables: 0, bytes: 1e6 }, { number: 2, pages: 12, tables: 1, bytes: 4.6e6 }];
  assert.equal(documentLine({ origin: { path: "/data/Geo96 Abstracts.pdf" }, versions }), "Geo96 Abstracts.pdf · 12 pages · 1 table · 4.6 MB");
  assert.equal(documentLine({ origin: { url: "https://example.org/a" }, versions: [{ number: 1, tables: 0, bytes: 2e5 }] }),
    "example.org/a · 0.2 MB");
});
