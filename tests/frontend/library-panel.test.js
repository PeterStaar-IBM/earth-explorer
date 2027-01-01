const assert = require("node:assert/strict");
const { test } = require("node:test");

// The size of a file comes from another script of the page.
globalThis.formatSize = (bytes) => `${(bytes / 1e6).toFixed(1)} MB`;
const { documentLine, formatLabel, madeWith, editedLine, versionToOpen, versionLabel, madeLine, metadataChanges, bibtex, authorName, affiliationsOf } = require("../../src/frontend/renderer/panels/library-panel.js");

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
  const smith = { last_name: "Smith", first_name: "A." };
  const current = { title: "Birba Field", authors: [smith], year: 2006, journal: "GeoArabia" };
  // The authors come from the rows of the form: an empty row is left out, and so are empty parts.
  const row = (first, last, affiliations = "", equal = false) => ({ first_name: first, last_name: last, orcid: "",
    affiliations: affiliations.split(";"), equal_contribution: equal, corresponding: false });
  assert.deepEqual(metadataChanges(current, {
    title: "Birba Field", authors: [row("A.", "Smith"), row(" B. ", "Jones", "ETH Zurich; ; ETH Zurich", true), row("", "")],
    year: "2006", journal: "", keywords: " carbonates ", entry_type: "article", summary: "",
  }), { set: { authors: [smith, { last_name: "Jones", first_name: "B.", affiliations: ["ETH Zurich"], equal_contribution: true }],
    keywords: ["carbonates"], entry_type: "article" }, remove: ["journal"] });
  assert.deepEqual(metadataChanges(current, { authors: [row("A.", "Smith")] }), { set: {}, remove: [] });
  assert.deepEqual(metadataChanges(current, { authors: [row("", "")] }), { set: {}, remove: ["authors"] });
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
    entry_type: "article", authors: [{ last_name: "Smith", first_name: "A." }, { last_name: "Jones", first_name: "B." }], year: 2006, journal: "GeoArabia", volume: "11",
    pages: "45 - 78", doi: "10.2113/geoarabia_11", keywords: ["carbonates", "Oman"], note: "Fields & basins",
    references: ["Lee, C., 2003. Tarim."],
  }), [
    "@article{smith2006lekhwair,",
    "  title    = {Lekhwair Field, Mender-Lekhwair Arch},",
    "  author   = {Smith, A. and Jones, B.},",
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

test("each affiliation is numbered once, and each author has the numbers of theirs", () => {
  const authors = [
    { last_name: "Müller", first_name: "Anna", affiliations: ["ETH Zurich", "University Hospital Zurich"] },
    { last_name: "Jones", affiliations: ["University Hospital Zurich"] },
    { last_name: "Lee", first_name: "C." },
  ];
  assert.deepEqual(affiliationsOf(authors),
    { affiliations: ["ETH Zurich", "University Hospital Zurich"], numbers: [[1, 2], [2], []] });
  assert.deepEqual(authors.map(authorName), ["Anna Müller", "Jones", "C. Lee"]);
});

test("a version that was made from another says what is new in it", () => {
  assert.equal(editedLine({ number: 1 }), null);
  assert.equal(editedLine({ edited: { from_version: 1, by: "describe_pictures", job: 12 } }), "Version 1 with descriptions of pictures, job #12");
  assert.equal(editedLine({ edited: { from_version: 2, by: "repair_headings", job: 13 } }), "Version 2 with other levels of headings, job #13");
  assert.equal(editedLine({ edited: { from_version: 3, by: "undo", job: 13 } }), "Version 3 with changes undone, job #13");
});

test("a link to a document opens its newest version, and a version chosen by its number that one", () => {
  const versions = [{ number: 1 }, { number: 2, edited: { from_version: 1, by: "describe_pictures", job: 16 } }, { number: 4 }];
  const asset = { versions };
  assert.equal(versionToOpen({ asset, version: versions[0] }, false).number, 4);
  assert.equal(versionToOpen({ asset, version: versions[1] }, true).number, 2);
  assert.deepEqual(versions.map((version) => versionLabel(asset, version)),
    ["version 1", "version 2 · descriptions of pictures, job #16", "version 4 (latest)"]);
});

test("the contents are nested lists, also when levels are left out", () => {
  const node = (tag) => ({ tag, children: [], append(...more) { this.children.push(...more); } });
  globalThis.document = { createElement: node };
  const { contentsList } = require("../../src/frontend/renderer/panels/library-panel.js");
  const shape = (list) => list.children.map(({ children: [line, below] }) => (below ? [line.children[0], shape(below)] : line.children[0]));
  const heading = (number, text, parent) => ({ heading: number, text, parent });
  const list = contentsList([heading(1, "Title", null), heading(2, "1", 1), heading(3, "1.1.1", 2), heading(4, "1.2", 2), heading(5, "2", 1), heading(6, "Annex", null)],
    ({ text }) => [text]);
  assert.deepEqual(shape(list), [["Title", [["1", ["1.1.1", "1.2"]], "2"]], "Annex"]);
  delete globalThis.document;
});
