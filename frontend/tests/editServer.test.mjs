import test from "node:test";
import assert from "node:assert/strict";
import { openProjectEdits } from "../src/editsFile.ts";
import { clear } from "../src/editModel.ts";

const key = "project-history-key";
const scope = JSON.stringify(["archscope-instances-v1", key, 4, "infra"]);
const original = { ...clear, hidden: ["old"] };
const change = { ...clear, hidden: ["next"] };
const empty = { version: 1, view_key: key, revision: 0, edit: null };
function open(api, legacy = () => undefined, id = scope) {
  return openProjectEdits(id, api, legacy, () => {});
}

test("only the exact view can be saved, never before its revision is known", async () => {
  const gate = Promise.withResolvers();
  const requests = [];
  const session = open(
    async (path, verb, body) => {
      requests.push([path, verb, body]);
      if (verb === "GET") return gate.promise;
      return { revision: 8 };
    },
    () => assert.fail("must prefer the server"),
  );
  assert.equal(session.state, "loading");
  await session.save(change);
  assert.equal(requests.length, 1);
  gate.resolve({ ...empty, revision: 7, edit: original });
  await session.loaded;
  assert.deepEqual(session.edit, original);
  await session.save(change);
  assert.deepEqual(requests, [
    ["edits?mode=4&repository=infra&instances=true", "GET", undefined],
    [
      "edits",
      "PUT",
      {
        version: 1,
        revision: 7,
        view_key: key,
        repository: "infra",
        mode: 4,
        instances: true,
        edit: change,
      },
    ],
  ]);
  assert.equal(session.state, "ready");
});
test("browser edits are a read-only fallback for an uninitialized project and are not sent on load", async () => {
  const requests = [];
  const view = JSON.stringify(["archscope-layout-v1", key, 0, ""]);
  const session = open(
    async (...r) => {
      requests.push(r);
      return r[1] === "GET" ? empty : { revision: 1 };
    },
    () => original,
    view,
  );
  await session.loaded;
  assert.equal(session.legacy, true);
  assert.deepEqual(session.edit, original);
  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], "edits?mode=0&repository=&instances=false");
  await session.save(change);
  assert.equal(requests[1][2].revision, 0);
  assert.equal(session.legacy, false);
});
test("foreign history, unknown versions, corrupt loads and inconsistent revisions cannot open a writer", async () => {
  for (const reply of [
    null,
    {},
    { ...empty, version: 2 },
    { ...empty, revision: 3 },
    { ...empty, revision: -1 },
    { ...empty, view_key: "new" },
    { ...empty, revision: 1, edit: {} },
    { ...empty, edit: change },
  ]) {
    let count = 0;
    const session = open(async () => {
      count++;
      return reply;
    });
    await session.loaded;
    assert.equal(session.state, "load_failed");
    await session.save(change);
    assert.equal(count, 1);
  }
});
test("a damaged browser fallback can be skipped explicitly, only after an empty project response", async () => {
  let damaged = "{";
  const saves = [];
  const session = open(
    async (path, method, payload) => {
      if (method === "GET") return empty;
      saves.push(payload);
      return { revision: 1 };
    },
    () => JSON.parse(damaged),
  );
  await session.loaded;
  assert.equal(session.state, "legacy_failed");
  await session.save(change);
  assert.equal(saves.length, 0);
  session.skipLegacy();
  assert.equal(session.state, "ready");
  assert.equal(session.edit, undefined);
  assert.equal(saves.length, 0);
  await session.save(change);
  assert.equal(saves[0].revision, 0);
  assert.equal(damaged, "{");
  const badRemote = open(async () => ({ ...empty, revision: 2, edit: {} }));
  await badRemote.loaded;
  badRemote.skipLegacy();
  assert.equal(badRemote.state, "load_failed");
});
test("rapid actions, undo and redo use successive server revisions without overlapping requests", async () => {
  const gate = Promise.withResolvers(),
    writes = [];
  const session = open(async (path, method, payload) => {
    if (method === "GET") return empty;
    writes.push(payload);
    if (writes.length === 1) await gate.promise;
    return { revision: writes.length };
  });
  await session.loaded;
  const request = session.save(original);
  session.save(clear);
  session.save(change);
  assert.deepEqual(session.edit, change);
  assert.equal(writes.length, 1);
  gate.resolve();
  await request;
  assert.deepEqual(
    writes.map((r) => r.revision),
    [0, 1],
  );
  assert.deepEqual(writes.at(-1).edit, change);
  assert.equal(session.state, "ready");
});
test("conflicts or malformed write acknowledgements preserve the latest draft for export and stop writes", async () => {
  for (const reply of [null, { revision: 0 }, { revision: 99 }]) {
    const writes = [];
    const session = open(async (path, method, payload) => {
      if (method === "GET") return empty;
      writes.push(payload);
      if (!reply) throw Error("409");
      return reply;
    });
    await session.loaded;
    const pending = session.save(original);
    session.save(change);
    await pending;
    await session.save(clear);
    assert.equal(session.state, "write_failed");
    assert.deepEqual(session.edit, change);
    assert.equal(writes.length, 1);
  }
});
