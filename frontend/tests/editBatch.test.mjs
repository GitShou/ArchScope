import test from "node:test";
import assert from "node:assert/strict";
import {
  applyEdits,
  clear,
  selectCards,
  groupCards,
  hideCards,
  recordEdit,
  stepEdit,
} from "../src/editModel.ts";
import { pinSelectionAt, position } from "../src/position.ts";

const nodes = Object.fromEntries(
  ["a", "b", "c"].map((id) => [id, { id, type: "AWS::S3::Bucket" }]),
);
const pair = ["a", "b"];
const base = {
  pos: { a: { x: 10, y: 30 }, b: { x: 220, y: 30 }, c: { x: 660, y: 30 } },
  frames: [],
  paths: [],
  w: 1000,
  h: 300,
};
test("control or shift toggles visible cards without replacing the primary selection", () => {
  assert.deepEqual(selectCards(["a"], "b", true), pair);
  assert.deepEqual(selectCards(pair, "a", true), ["b"]);
  assert.deepEqual(selectCards(["a"], "a", true), []);
  assert.deepEqual(selectCards(pair, "c", false), ["c"]);
});

test("the selection translates as a unit from displayed positions, including occupied old slots", () => {
  const pins = pinSelectionAt(base, base, pair, "a", { x: 220, y: 30 });
  assert.deepEqual(pins, { a: { x: 220, y: 30 }, b: { x: 430, y: 30 } });
  const rendered = position(base, [], pins);
  assert.deepEqual(rendered.pos, { ...base.pos, ...pins });
  assert.deepEqual(
    pinSelectionAt(base, rendered, pair, "b", { x: 230, y: 60 }),
    {
      a: { x: 20, y: 60 },
      b: { x: 230, y: 60 },
    },
  );
  assert.equal(
    pinSelectionAt(base, base, pair, "b", { x: 480, y: 30 }),
    undefined,
  );
  assert.equal(
    pinSelectionAt(base, base, ["a", "absent"], "a", { x: 40, y: 30 }),
    undefined,
  );
});

test("a previously rejected pin cannot take a vacated slot or split a selected pair", () => {
  const layout = {
    ...base,
    w: 1200,
    h: 165,
    pos: { a: { x: 0, y: 30 }, b: { x: 240, y: 30 }, c: { x: 480, y: 30 } },
  };
  const prior = { a: { x: 245, y: 30 } };
  const shown = position(layout, [], prior);
  assert.deepEqual(shown.pos, layout.pos);
  for (const dx of [200, 220]) {
    const moved = pinSelectionAt(layout, shown, ["b", "c"], "b", {
      x: 240 + dx,
      y: 30,
    });
    assert.ok(moved);
    const pins = { ...prior, ...moved };
    const result = position(layout, [], pins);
    assert.deepEqual(result.pos, {
      a: { x: 0, y: 30 },
      b: { x: 240 + dx, y: 30 },
      c: { x: 480 + dx, y: 30 },
    });
    assert.deepEqual(prior, { a: { x: 245, y: 30 } });
  }
});
test("a tighter frame bounds the entire movement, keeping distances", () => {
  const framed = { ...base, frames: [{ x: 210, y: 0, w: 260, h: 180 }] };
  const pins = pinSelectionAt(framed, framed, pair, "a", { x: 300, y: 205 });
  assert.deepEqual(pins, { a: { x: 60, y: 94 }, b: { x: 270, y: 94 } });
});

test("bulk hide, grouping and movement are separate undo steps and redo is discarded on a new edit", () => {
  const original = { steps: [clear], index: 0 };
  const moved = recordEdit(original, {
    pins: pinSelectionAt(base, base, pair, "a", { x: 20, y: 30 }),
  });
  const grouped = recordEdit(moved, {
    groups: groupCards(clear, pair, "pair", "group-ab"),
  });
  const group = grouped.steps[grouped.index];
  assert.equal(applyEdits({ nodes }, [], group).nodes.a.manualGroup, "pair");
  assert.equal(groupCards(group, ["a", "c"], "new", "group-cd"), undefined);
  assert.equal(groupCards(group, ["c", "d"], "pair", "group-cd"), undefined);
  assert.equal(
    groupCards(group, ["c", "group-ab"], "new", "group-cd"),
    undefined,
  );
  const hidden = recordEdit(grouped, { hidden: hideCards(group, pair) });
  assert.deepEqual(
    Object.keys(applyEdits({ nodes }, [], hidden.steps[hidden.index]).nodes),
    ["c"],
  );
  const undone = stepEdit(hidden, -1);
  assert.equal(undone.steps[undone.index], group);
  assert.equal(stepEdit(undone, 1).steps[3], hidden.steps[3]);
  const branch = recordEdit(undone, { hidden: ["c"] });
  assert.equal(branch.steps.length, 4);
  assert.equal(stepEdit(branch, 1), branch);
  assert.deepEqual(stepEdit(stepEdit(undone, -1), -1).steps[0], clear);
  assert.deepEqual(clear.pins, {});
});

test("dragging a visible card cannot rewrite or reactivate a temporarily hidden, rejected pin", () => {
  const hidden = {
    nodes: { b: nodes.b, c: nodes.c },
    pins: { a: { ...base.pos.b } },
  };
  const fixed = position(base, [], hidden.pins);
  assert.deepEqual(fixed.revertedPins, ["a"]);
  const next = pinSelectionAt(
    base,
    fixed,
    ["c"],
    "c",
    { x: 700, y: 30 },
    hidden,
  );
  assert.deepEqual(next, { c: { x: 700, y: 30 } });
  assert.equal(
    pinSelectionAt(base, fixed, ["b"], "b", { x: 440, y: 30 }, hidden),
    undefined,
  );
  assert.equal(
    pinSelectionAt(base, fixed, ["a"], "a", { x: 12, y: 30 }, hidden),
    undefined,
  );
  assert.deepEqual(hidden.pins, { a: base.pos.b });
});
