import test from "node:test";
import assert from "node:assert/strict";
import { applyEdits, linkKey } from "../src/editModel.ts";
import {
  openEditStore,
  restore,
  serialize,
  restoreStored,
} from "../src/editsFile.ts";
import { pinAt, position } from "../src/position.ts";

const graph = {
  nodes: Object.fromEntries(["a", "b", "c"].map((id) => [id, { id }])),
};
const edge = { a: "a", b: "c", label: "PutItem", kind: "code" };
const lines = [
  { ...edge, src: "example.py:1" },
  { ...edge, src: "example.py:4" },
  { ...edge, src: "example.py:1", kind: "inferred", inferred: true },
  { ...edge, kind: "DATA_ACCESS", evidence: "example.yaml:6" },
  { ...edge, kind: "TRAFFIC", evidence: "example.yaml:6" },
];
const initial = {
  pins: {},
  hidden: [],
  muted: [],
  added: [],
  groups: [{ id: "group-ab", members: ["a", "b"], name: "pair", closed: true }],
};

test("connection edits survive folding, unfolding, undo and reloading", () => {
  const keys = lines.map(linkKey);
  assert.equal(new Set(keys).size, lines.length);
  const folded = applyEdits(graph, lines, initial);
  assert.ok(folded.lines.every((l) => l.a === "group-ab"));
  assert.deepEqual(folded.lines.map(linkKey), keys);
  const muted = { ...initial, muted: [linkKey(folded.lines[0])] };
  for (const state of [
    muted,
    { ...muted, groups: [] },
    restore(serialize(muted)),
  ])
    assert.deepEqual(
      applyEdits(graph, lines, state).lines.map(linkKey),
      keys.slice(1),
    );
  assert.deepEqual(applyEdits(graph, lines, initial).lines.map(linkKey), keys);
  assert.equal(lines[0].a, "a");
});

test("legacy mute keys match both original and collapsed endpoints", () => {
  for (const a of ["a", "group-ab"]) {
    const state = { ...initial, muted: [JSON.stringify([a, "c", "PutItem"])] };
    assert.deepEqual(applyEdits(graph, lines, state).lines, []);
  }
});

test("stored edits use the portable validator with legacy defaults", () => {
  const legacy = {
    pins: { a: { x: 1, y: 3 } },
    hidden: [],
    muted: [],
    added: [],
  };
  assert.deepEqual(
    restoreStored(JSON.stringify(legacy)),
    restore(serialize(legacy)),
  );
  for (const value of [
    "",
    "null",
    "{}",
    '{"pins":[]}',
    JSON.stringify({ ...legacy, added: [{}] }),
  ])
    assert.throws(() => restoreStored(value));
});

test("invalid or unreadable browser data cannot be overwritten", () => {
  const values = new Map([["old", "{invalid"]]);
  const storage = {
    getItem(key) {
      if (key === "blocked") throw Error("denied");
      return values.get(key) ?? null;
    },
    setItem: (key, data) => values.set(key, data),
  };
  for (const scope of ["old", "blocked"])
    assert.throws(() => openEditStore(scope, storage).save(initial));
  assert.equal(values.get("old"), "{invalid");
  assert.equal(values.has("blocked"), false);
  openEditStore("fresh", storage).save(initial);
  assert.deepEqual(
    openEditStore("fresh", storage).data,
    restore(serialize(initial)),
  );
});

test("browser edits reject a stale save after another tab writes or deletes the diagram", () => {
  const values = new Map();
  const storage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, data) => values.set(key, data),
  };
  const tab = openEditStore("scope", storage);
  const stale = openEditStore("scope", storage);
  tab.save(initial);
  const edited = { ...initial, hidden: ["b"] };
  tab.save(edited);
  assert.throws(() => stale.save(initial));
  assert.deepEqual(openEditStore("scope", storage).data.hidden, ["b"]);
  values.delete("scope");
  assert.throws(() => tab.save(initial));
  assert.equal(values.size, 0);
});

test("a failed browser write does not advance the stored version", () => {
  let current = null;
  let blocked = true;
  const tab = openEditStore("scope", {
    getItem: () => current,
    setItem: (_, data) => {
      if (blocked) throw Error("quota");
      current = data;
    },
  });
  assert.throws(() => tab.save(initial), /quota/);
  assert.equal(current, null);
  blocked = false;
  tab.save(initial);
  assert.deepEqual(restoreStored(current), restore(serialize(initial)));
});

test("free-form names round-trip without allowing reserved object keys", () => {
  const values = new Map();
  const storage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, data) => values.set(key, data),
  };
  for (const name of ["prototype", "constructor", "__proto__"]) {
    const edit = {
      ...initial,
      pins: { c: { x: 12, y: 32 } },
      external: { "manual-abc": name },
      groups: [{ ...initial.groups[0], name }],
    };
    openEditStore("scope", storage).save(edit);
    const read = openEditStore("scope", storage).data;
    assert.deepEqual(read, restore(serialize(edit)));
    assert.deepEqual(read.external, edit.external);
    assert.deepEqual(read.groups, edit.groups);
    assert.deepEqual(read.pins, edit.pins);
    const invalid = { ...edit, pins: { [name]: { x: 1, y: 2 } } };
    assert.throws(() => restore(serialize(invalid)));
    assert.throws(() => openEditStore("scope", storage).save(invalid));
    assert.deepEqual(openEditStore("scope", storage).data, read);
  }
});

test("a sequence of valid drops can swap positions and reload a cycle", () => {
  const base = {
    w: 1000,
    h: 200,
    paths: [],
    frames: [],
    pos: { a: { x: 0, y: 0 }, b: { x: 250, y: 0 }, c: { x: 500, y: 0 } },
  };
  const pins = {};
  function drop(id, x) {
    const point = { x, y: 0 };
    const next = pinAt(base, position(base, [], pins), id, point);
    assert.deepEqual(next, point);
    pins[id] = next;
    assert.deepEqual(position(base, [], pins).pos, { ...base.pos, ...pins });
  }
  drop("a", 750);
  drop("b", 0);
  drop("a", 250);
  drop("a", 750);
  drop("c", 250);
  drop("a", 500);
  const loaded = restore(serialize({ ...initial, pins })).pins;
  assert.deepEqual(position(base, [], loaded).pos, pins);
  assert.deepEqual(
    position(base, [], { a: base.pos.b, b: base.pos.c }).pos,
    base.pos,
  );
});

test("a rejected drop keeps the previous pin, including after reload", () => {
  const base = {
    w: 800,
    h: 500,
    paths: [],
    frames: [],
    pos: { a: { x: 0, y: 0 }, b: { x: 300, y: 0 } },
  };
  const pins = { a: { x: 0, y: 200 } };
  const displayed = position(base, [], pins);
  for (const layout of [base, displayed])
    assert.equal(pinAt(base, layout, "a", { x: 300, y: 0 }), undefined);
  assert.deepEqual(
    position(base, [], restore(serialize({ ...initial, pins })).pins).pos.a,
    pins.a,
  );
  const framed = { ...base, frames: [{ x: 0, y: 0, w: 270, h: 280 }] };
  assert.deepEqual(pinAt(framed, displayed, "a", { x: 900, y: 900 }), {
    x: 70,
    y: 194,
  });
  assert.deepEqual(pinAt(base, displayed, "a", { x: 300, y: 95 }), {
    x: 300,
    y: 95,
  });
});
