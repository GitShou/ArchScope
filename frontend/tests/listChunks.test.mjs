import test from "node:test";
import assert from "node:assert/strict";
import { listChunks } from "../src/listChunks.ts";

test("small lists retain their natural height and original rows", () => {
  const rows = Object.freeze(Array.from({ length: 499 }, (_, id) => ({ id })));
  const [group] = listChunks(rows, 60);
  assert.equal(group.items, rows);
  assert.equal(group.style, undefined);
});

test("large lists keep all rows in the supplied order and estimate the last group separately", () => {
  for (const count of [500, 501, 10000]) {
    const rows = Object.freeze(
      Array.from({ length: count }, (_, id) => ({ id })).reverse(),
    );
    const chunks = listChunks(rows, 75);
    assert.deepEqual(
      chunks.flatMap((group) => group.items),
      rows,
    );
    for (const { items, style } of chunks) {
      assert.ok(items.length > 0 && items.length <= 50);
      assert.equal(style.contentVisibility, "auto");
      assert.equal(
        style.containIntrinsicBlockSize,
        "auto " + items.length * 75 + "px",
      );
    }
  }
});
