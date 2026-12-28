const assert = require("node:assert/strict");
const { test } = require("node:test");

// The size of a file comes from another script of the page.
globalThis.formatSize = (bytes) => `${(bytes / 1e6).toFixed(1)} MB`;
const { documentLine, formatLabel, madeWith, madeLine, metadataChanges, bibtex } = require("../../src/frontend/renderer/panels/library-panel.js");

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

test("a version says how it was made", () => {
  assert.deepEqual(madeWith({ pipeline: "standard", converter: "app_models", docling: "2.159.2",
    model_repo: "docling-project/docling-layout-heron", model_revision: "8f39ad3c0b4c58e9c2d2c84a38465abf757272d8" }), {
    text: "Standard pipeline (layout, tables and OCR) · Docling 2.159.2",
    title: "docling-project/docling-layout-heron at 8f39ad3c0b4c",
  });
  assert.equal(madeWith({ pipeline: "vlm", model: "granite_docling_v2_2b", engine: "mlx", engine_version: "0.8.6",
    docling: "2.159.2" }).text, "granite_docling_v2_2b (VLM, MLX 0.8.6) · Docling 2.159.2");
  assert.equal(madeWith({ pipeline: "vlm", model: "granite_docling_v2_2b", reported: "request", docling: "2.159.0" }).text,
    "granite_docling_v2_2b (VLM), as requested · Docling 2.159.0");
  assert.equal(madeWith({ converter: "service", docling: "2.150.0" }).text, "Docling Serve, pipeline unknown · Docling 2.150.0");
  assert.equal(madeWith({ pipeline: "import", converter: "import", docling: "2.159.2" }).text, "Kept as DocLang");
  assert.deepEqual(madeWith(undefined), { text: "", title: "" });
});

test("the line above a list that a model or a pipeline filters", () => {
  assert.equal(madeLine({}), "");
  assert.equal(madeLine({ model: "granite_docling_v2_2b" }),
    "Only the documents whose current version was made with the model granite_docling_v2_2b");
  assert.equal(madeLine({ model: "smoldocling", pipeline: "vlm" }),
    "Only the documents whose current version was made with the model smoldocling and the vlm pipeline");
});

test("the metadata form sends only what changed, and an empty field removes it", () => {
  const current = { title: "Birba Field", authors: ["A. Smith"], year: 2006, journal: "GeoArabia" };
  assert.deepEqual(metadataChanges(current, {
    title: "Birba Field", authors: "A. Smith; B. Jones ;", year: "2006", journal: "", keywords: " carbonates ",
    entry_type: "article", summary: "",
  }), { set: { authors: ["A. Smith", "B. Jones"], keywords: ["carbonates"], entry_type: "article" }, remove: ["journal"] });
  // An empty title gives back the one in the file; a year that is no number goes to the backend, which says why.
  assert.deepEqual(metadataChanges(current, { title: " ", year: "around 2006" }),
    { set: { year: "around 2006" }, remove: ["title"] });
  assert.deepEqual(metadataChanges({}, { title: "" }), { set: {}, remove: [] });
  // References come one on each line, since a reference often has semicolons.
  assert.deepEqual(metadataChanges({}, { references: "Smith, A.; Jones, B., 2001. Oman.\n\n Lee, C., 2003. Tarim. " }),
    { set: { references: ["Smith, A.; Jones, B., 2001. Oman.", "Lee, C., 2003. Tarim."] }, remove: [] });
});

test("a BibTeX entry comes from the title and the metadata", () => {
  assert.equal(bibtex("Lekhwair Field, Mender-Lekhwair Arch", {
    entry_type: "article", authors: ["A. Smith", "Jones, B."], year: 2006, journal: "GeoArabia", volume: "11",
    pages: "45 - 78", doi: "10.2113/geoarabia_11", keywords: ["carbonates", "Oman"], note: "Fields & basins",
    affiliations: ["Sultan Qaboos University"], references: ["Lee, C., 2003. Tarim."],
  }), [
    "@article{smith2006lekhwair,",
    "  title    = {Lekhwair Field, Mender-Lekhwair Arch},",
    "  author   = {A. Smith and Jones, B.},",
    "  year     = {2006},",
    "  journal  = {GeoArabia},",
    "  volume   = {11},",
    "  pages    = {45--78},",
    "  doi      = {10.2113/geoarabia_11},",
    "  keywords = {carbonates, Oman},",
    "  note     = {Fields \\& basins},",
    "}",
  ].join("\n"));
  assert.equal(bibtex("Report", {}), "@misc{report,\n  title = {Report},\n}");
});
