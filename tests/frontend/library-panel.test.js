const assert = require("node:assert/strict");
const { test } = require("node:test");

// The size of a file comes from another script of the page.
globalThis.formatSize = (bytes) => `${(bytes / 1e6).toFixed(1)} MB`;
const { documentLine, formatLabel } = require("../../src/frontend/renderer/panels/library-panel.js");

test("a document without page images shows its format instead", () => {
  assert.equal(formatLabel({ versions: [{ format: "pdf" }, { format: "html" }] }), "HTML");
  assert.equal(formatLabel({ versions: [{ format: "asciidoc" }] }), "ADOC");
  assert.equal(formatLabel({ versions: [{ format: "calendar" }] }), "ICS");
  assert.equal(formatLabel({ versions: [{ format: "docx" }] }), "DOCX");
  assert.equal(formatLabel({ versions: [{}] }), "DOC");
});

test("the line under a title has the file, the pages and tables that it has, and the size", () => {
  const versions = [{ number: 1, pages: 3, tables: 0, bytes: 1e6 }, { number: 2, pages: 12, tables: 1, bytes: 4.6e6 }];
  assert.equal(documentLine({ origin: { path: "/data/Geo96 Abstracts.pdf" }, versions }), "Geo96 Abstracts.pdf · 12 pages · 1 table · 4.6 MB");
  assert.equal(documentLine({ origin: { url: "https://example.org/a" }, versions: [{ number: 1, tables: 0, bytes: 2e5 }] }),
    "example.org/a · 0.2 MB");
});
