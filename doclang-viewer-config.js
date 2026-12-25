// Settings of the DocLang viewer in the Library. scripts/fetch-doclang-viewer.sh copies this file over the
// viewer's own config.js. See vendor/doclang-viewer/API.md upstream, "config.js".
window.DOCLANG_CONFIG = {
  features: {
    // Documents in the library are read, not edited. This also leaves out the OCR, which downloads a model.
    editing: "never",
    // No sample documents.
    demo: "never",
  },
};
