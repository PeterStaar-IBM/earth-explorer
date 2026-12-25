// Serves the DocLang viewer at doclang-viewer://viewer/, from vendor/doclang-viewer/ only.
// A protocol of its own, and not file://, lets the viewer fetch its files and start its workers, and gives it
// a Content-Security-Policy of its own: it reaches nothing outside this folder.
const path = require("node:path");

const SCHEME = "doclang-viewer";
const HOST = "viewer";
const ORIGIN = `${SCHEME}://${HOST}`;
// vendor/ is at the top of the repository; this file is in src/frontend/main/.
const ROOT = path.join(__dirname, "..", "..", "..", "vendor", "doclang-viewer");
const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json",
  ".webmanifest": "application/manifest+json",
  ".xsd": "application/xml",
  ".wasm": "application/wasm",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
  ".woff": "font/woff",
  ".ttf": "font/ttf",
};
// WebAssembly is for checking documents against the DocLang schema. Pictures and media come from the document.
const POLICY = [
  "default-src 'none'",
  "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "media-src 'self' blob:",
  "font-src 'self' data:",
  "connect-src 'self' blob: data:",
  "worker-src 'self' blob:",
  "manifest-src 'self'",
  "base-uri 'none'",
  "form-action 'none'",
].join("; ");

// The file that a viewer address means, or null for anything outside the viewer's folder.
function viewerFile(address, root = ROOT) {
  let url;
  try {
    url = new URL(address);
  } catch {
    return null;
  }
  if (url.protocol !== `${SCHEME}:` || url.host !== HOST) {
    return null;
  }
  let relative;
  try {
    relative = decodeURIComponent(url.pathname).replace(/^\/+/, "") || "index.html";
  } catch {
    return null;
  }
  const file = path.resolve(root, relative);
  if (!file.startsWith(root + path.sep) || !TYPES[path.extname(file).toLowerCase()]) {
    return null;
  }
  return file;
}

// Before the app is ready.
function registerViewerScheme(protocol) {
  protocol.registerSchemesAsPrivileged([{
    scheme: SCHEME, privileges: { standard: true, secure: true, supportFetchAPI: true, codeCache: true },
  }]);
}

// Once the app is ready.
function handleViewerProtocol(protocol, readFile) {
  protocol.handle(SCHEME, async (request) => {
    const file = viewerFile(request.url);
    if (!file) {
      return new Response("Not found", { status: 404 });
    }
    try {
      const body = await readFile(file);
      return new Response(body, {
        headers: {
          "Content-Type": TYPES[path.extname(file).toLowerCase()],
          "Content-Security-Policy": POLICY,
          "X-Content-Type-Options": "nosniff",
        },
      });
    } catch {
      return new Response("Not found", { status: 404 });
    }
  });
}

module.exports = { ORIGIN, SCHEME, viewerFile, registerViewerScheme, handleViewerProtocol };
