const assert = require("node:assert/strict");
const { test } = require("node:test");
const { endText } = require("../../src/frontend/renderer/job-card.js");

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
