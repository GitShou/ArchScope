import assert from "node:assert/strict";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";
import { project, drawio } from "../src/share.ts";
import { renderHtml, sharedSnapshot } from "../src/standalone.ts";
import contract from "./shareContract.json" with { type: "json" };

// Bundle the document sender as the UI does, including its policy import.
const code = buildSync({
  entryPoints: [
    fileURLToPath(new URL("../src/documentData.ts", import.meta.url)),
  ],
  write: false,
  bundle: true,
  format: "esm",
}).outputFiles[0].contents;
const { drawing } = await import(
  "data:text/javascript;base64," + Buffer.from(code).toString("base64")
);

const { input, levels, forbidden } = contract;
const locations = input.nodes.map((_, i) => ({ x: i * 250, y: 0 }));
const pos = Object.fromEntries(
  input.nodes.map(({ id }, i) => [id, locations[i]]),
);

for (const [level, expected] of Object.entries(levels)) {
  test(level + " sends the agreed document and exports the same graph", () => {
    const graph = { comparison: input.comparison };
    const payload = drawing(
      graph,
      input.nodes,
      input.links,
      level,
      input.title,
      4,
      pos,
    );
    // Compare the full JSON submitted to the server, including metadata exclusions.
    assert.deepEqual(JSON.parse(JSON.stringify(payload)), {
      ...expected,
      depth: 4,
      nodes: expected.nodes.map((node, i) => ({ ...node, ...locations[i] })),
    });

    const data = project(input.nodes, input.links, level);
    const nodes = expected.nodes.map(({ id, name, type }) => ({
      id,
      name,
      type,
    }));
    assert.deepEqual(data, { nodes, edges: expected.edges });
    const xml = drawio(data, locations);
    const decoded = xml
      .replaceAll("&lt;", "<")
      .replaceAll("&gt;", ">")
      .replaceAll("&quot;", '"')
      .replaceAll("&amp;", "&");
    for (const { id, name, type } of nodes) {
      assert.ok(
        decoded.includes(`id="${id}" value="${name}&#10;${type}"`),
      );
    }
    for (const { from, to, label } of expected.edges) {
      assert.ok(
        decoded.includes(
          `value="${label}" source="${from}" target="${to}"`,
        ),
      );
    }

    const files = [JSON.stringify(payload), xml];
    if (level !== "local") {
      const html = renderHtml(sharedSnapshot(data, false), "void 0", "body{}");
      const snapshot = JSON.parse(
        html.match(/id="archscope-snapshot">(.+?)<\/script>/)[1],
      );
      assert.deepEqual(
        Object.values(snapshot.graph.nodes).map(
          ({ id, logical_id: name, type }) => ({ id, name, type }),
        ),
        nodes,
      );
      assert.deepEqual(
        snapshot.sharedLinks,
        expected.edges.map(({ from, to, ...attrs }) => ({
          a: from,
          b: to,
          ...attrs,
        })),
      );
      files.push(html);
    }
    for (const rule of forbidden) {
      if (!rule.levels.includes(level)) continue;
      for (const token of rule.tokens)
        assert.ok(
          files.every((file) => !file.includes(token)),
          "leaked " + token,
        );
    }
  });
}

test("the team mask covers full digit runs independently in names and types", () => {
  for (const [raw, masked] of contract.boundaries) {
    const node = { id: "a", type: raw, logical_id: raw };
    const result = project([node], [], "team");
    assert.deepEqual(result.nodes, [{ id: "n1", name: masked, type: masked }]);
  }
});
