const assert = require("node:assert/strict");
const { test } = require("node:test");
const { EMPTY_MAP, MAX_TURNS, changedMap, restoreMap, restoreTurns } = require("../../src/frontend/renderer/session-restore");

const answer = (text) => [{ type: "model_request", step: 1 }, { type: "answer", text }, { type: "finished", status: "complete" }];

test("a saved session gives the model back its memory", () => {
  const entries = [
    { type: "user", text: "wells" },
    { type: "model_request", step: 1 }, { type: "thinking", text: "Hm" }, { type: "answer", text: "Searching " },
    { type: "user", text: "/services" }, { type: "answer", text: "now." },
    { type: "tool_call", id: "a", name: "find", arguments: { area: "Texas" } },
    { type: "tool_result", id: "a", output: { found: 2 } },
    { type: "model_request", step: 2 }, { type: "answer", text: "Two." }, { type: "finished", status: "complete" },
    { type: "user", text: "story" }, { type: "model_request", step: 1 }, { type: "answer", text: "Once" },
    // A new question stops the answer, so it comes first in the log.
    { type: "user", text: "Lyon?" }, { type: "finished", status: "stopped" }, ...answer("A city."),
    { type: "user", text: "old" }, { type: "model", status: "complete", text: "Old answer" },
  ];
  const turns = restoreTurns(entries);
  assert.deepEqual(turns.map(({ question, answer }) => [question, answer]), [["wells", "Two."], ["Lyon?", "A city."], ["old", "Old answer"]]);
  assert.deepEqual(turns[0].messages, [
    { role: "assistant", content: "Searching now.", tool_calls: [
      { id: "a", type: "function", function: { name: "find", arguments: '{"area":"Texas"}' } }] },
    { role: "tool", tool_call_id: "a", content: '{"found":2}' },
    { role: "assistant", content: "Two." },
  ]);
  // It is not known who answered, or where: nothing is made up.
  assert.deepEqual([turns[0].agent, turns[0].destination, turns[0].references, turns[2].destination], [null, null, [], null]);
  const many = Array.from({ length: 15 }, (_, index) => [{ type: "user", text: `q${index}` }, ...answer("ok")]).flat();
  assert.deepEqual([restoreTurns(many).length, restoreTurns(many).at(-1).question], [MAX_TURNS, "q14"]);
});

test("a saved session shows its last map again", async () => {
  const files = {
    1: { keep: false, sets: ["a"], place: "Nigeria" }, 2: { keep: true, sets: ["b"], place: null }, 3: { display_name: "Lyon" },
  };
  const loaded = [];
  const load = async ({ data }) => {
    loaded.push(data);
    return files[data];
  };
  const markers = (data, keep) => ({ type: "markers", keep, data });
  const entries = [markers(9, false), { type: "place", data: 8 }, markers(1, false), markers(2, true), { type: "place", data: 3 }];
  assert.deepEqual(await restoreMap(entries, load), { map: { sets: ["a", "b"], place: { display_name: "Lyon" }, circles: [], shapes: [], assets: [] }, complete: true });
  assert.deepEqual(loaded, [1, 2, 3], "only what is still on the map is loaded");
  assert.equal((await restoreMap(entries.slice(0, 3), load)).map.place, "Nigeria");
  assert.deepEqual(await restoreMap([...entries, { type: "clear" }], load), { map: EMPTY_MAP, complete: true });
  assert.equal((await restoreMap([{ type: "markers", sets: [] }], load)).complete, false);
  const deleted = await restoreMap([markers(1, false), { type: "markers", keep: true, assets: ["gone_v1"] }], async (entry) => {
    if (entry.assets) throw new Error("There is no dataset");
    return load(entry);
  });
  assert.deepEqual([deleted.complete, deleted.map.sets], [false, ["a"]]);
  assert.deepEqual(changedMap({ sets: ["a"], place: "x", circles: [] }, { markers: files[2] }), { sets: ["a", "b"], place: null, circles: [], shapes: [], assets: [] });
  // The tables of the results are kept, for the chat: added with keep, replaced without.
  const shown = changedMap(EMPTY_MAP, { markers: { sets: ["w"], assets: ["0a1b2c3d_v1"] } });
  assert.deepEqual(changedMap(shown, { markers: { keep: true, sets: ["x"], assets: ["1b2c3d4e_v2"] } }).assets, ["0a1b2c3d_v1", "1b2c3d4e_v2"]);
  assert.deepEqual(changedMap(shown, { markers: { sets: ["x"], assets: ["1b2c3d4e_v2"] } }).assets, ["1b2c3d4e_v2"]);
  assert.deepEqual(changedMap(shown, { place: { display_name: "Lyon" } }).assets, ["0a1b2c3d_v1"]);

  // Circles stay when results are added, and don't hide the place. Results with their own circle replace them.
  const circle = (label, keep) => ({ type: "circle", label, keep });
  const labels = async (...more) => (await restoreMap([...entries, ...more], load)).map.circles.map(({ label }) => label);
  assert.equal((await restoreMap([...entries, circle("x")], load)).map.place.display_name, "Lyon");
  assert.deepEqual(await labels(circle("w"), circle("x"), circle("y", true), markers(1, false)), ["x", "y"]);
  files[4] = { sets: ["c"], circles: [{ label: "own" }] };
  assert.deepEqual(await labels(circle("x"), markers(4, false)), ["own"]);
  assert.deepEqual(await labels(circle("x"), { type: "clear" }), []);

  // So do the features of maps in documents. Another map takes their place, unless they are kept.
  const shapes = (label, keep = false) => ({ type: "shapes", label, keep, features: [] });
  const drawn = async (...more) => (await restoreMap([...entries, ...more], load)).map.shapes.map(({ label }) => label);
  assert.deepEqual(await drawn(shapes("a"), shapes("b"), shapes("c", true), circle("x"), markers(1, false)), ["b", "c"]);
  assert.deepEqual(await drawn(shapes("a"), { type: "clear" }), []);
  assert.equal((await restoreMap([...entries, shapes("a")], load)).map.place.display_name, "Lyon");
});
