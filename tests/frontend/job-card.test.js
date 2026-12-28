const assert = require("node:assert/strict");
const { test } = require("node:test");
const { createJobCard, endText } = require("../../src/frontend/renderer/job-card.js");

test("the line at the end of a job tells new documents from those already in the library", () => {
  const job = (outcomes, collection = null, counts = { done: 7 }) =>
    ({ number: 3, state: "done", counts, overview: { outcomes, collection } });
  assert.equal(endText(job({ new: 1, unchanged: 6 }, "Basins", { done: 7, failed: 1 })),
    "Added 1 document to the library, and found 6 that were already in it. All are in the collection “Basins”. "
      + "1 file failed: /jobs show 3.");
  assert.equal(endText(job({ new: 2, version: 1, link: 1 })),
    "Added 2 documents to the library, saved 1 new version, and found 1 that was already in it.");
  assert.equal(endText(job({ link: 1 }, "Basins")), "Found 1 that was already in the library. It is in the collection “Basins”.");
  assert.equal(endText(job({})), "Nothing was added to the library.");
  // A job of the version before, without outcomes.
  assert.equal(endText({ number: 1, state: "done", counts: { done: 2 } }), "Added 2 documents to the library.");
});

// A small stand-in for the DOM: the card only makes elements, fills them and listens for clicks.
function fakeNode() {
  const node = {
    children: [], classList: { add() {} }, addEventListener() {},
    append(...items) { node.children.push(...items); },
    replaceChildren(...items) { node.children = items; },
  };
  return node;
}

test("the card says when its job has ended, once, so that an open Library view shows the new documents", async () => {
  globalThis.document = { createElement: fakeNode, hasFocus: () => true };
  // The line of a running job comes from the Jobs view, another script of the page.
  globalThis.progressBlock = () => fakeNode();
  const states = ["running", "done", "done"];
  const events = [];
  const call = async (method) => {
    if (method === "job") {
      return { number: 4, state: states.shift() ?? "done", kind_title: "Add to the library", title: "papers", total: 2,
        counts: { done: 2 }, started: true, overview: { outcomes: { new: 2 } } };
    }
    // The documents of the job come a little later than the job's end.
    await new Promise((resolve) => setTimeout(resolve, 50));
    return { items: [{ asset_id: "a1", outcome: "new", version: 1, title: "Notes" }], has_more: false };
  };
  const card = createJobCard({
    bubble: fakeNode(), call, number: 4, onShow: () => {},
    // Saving an entry takes a moment, as in the app.
    record: async (entry) => {
      if (entry.type === "asset") {
        await new Promise((resolve) => setTimeout(resolve, 50));
      }
      events.push(entry.type === "asset" ? `session has ${entry.id}` : entry.type);
    },
    onEnd: (job) => events.push(`ended ${job.state}`),
  });
  await new Promise((resolve) => setTimeout(resolve, 2300));
  card.stop();
  delete globalThis.document;
  delete globalThis.progressBlock;
  // The view loads again only after the documents are in the session, and only once.
  assert.deepEqual(events, ["app", "session has a1", "ended done"]);
});

test("the card shows the name of the folder of a job, not its path, and how long it ran", () => {
  const { jobName, duration } = require("../../src/frontend/renderer/job-card.js");
  assert.equal(jobName("~/data/GeoArabia/1996/Vol_1"), "Vol_1");
  assert.equal(jobName("/papers"), "papers");
  assert.equal(jobName("~/a/report.pdf and 5 more"), "~/a/report.pdf and 5 more");
  assert.equal(jobName("https://example.org/a"), "https://example.org/a");
  const ran = (seconds) => duration({ started: "2026-12-25T10:00:00Z", ended: new Date(Date.parse("2026-12-25T10:00:00Z") + seconds * 1000).toISOString() });
  assert.deepEqual([ran(40), ran(130), ran(120), ran(3900), ran(3600)], ["40 s", "2 min 10 s", "2 min", "1 h 5 min", "1 h"]);
  assert.equal(duration({ started: "2026-12-25T10:00:00Z", ended: null }), "");
});

test("progress counts pages when the backend does, else files", () => {
  const { progressOf } = require("../../src/frontend/renderer/panels/job-panel.js");
  const job = {
    state: "running", total: 8, items_name: ["file", "files"], counts: { done: 4, running: 1, waiting: 3 },
    seconds_left: 600,
    progress: { unit: "pages", done: 184, total: 397, seconds_left: 1260, current: [{ name: "nagyleng.pdf", pages: 31 }] },
  };
  assert.deepEqual(progressOf(job), {
    value: 184, max: 397, text: "184 of 397 pages · 4 of 8 files · about 21 min left",
    current: "Now: nagyleng.pdf (31 pages)",
  });
  // Without pages: the files, and the time of the items.
  const files = progressOf({ ...job, counts: { done: 2, failed: 1, waiting: 5 }, progress: { unit: "files", current: [] } });
  assert.deepEqual(files, { value: 3, max: 8, text: "3 of 8 files · 1 failed · about 10 min left", current: "" });
  assert.equal(progressOf({ ...job, state: "done", progress: null }).text, "4 of 8 files");
});
