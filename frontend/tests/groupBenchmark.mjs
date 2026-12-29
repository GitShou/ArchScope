// node frontend/tests/groupBenchmark.mjs [path/to/another/frontend/src]
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";
import assert from "node:assert/strict";

export function classifier(
  src = fileURLToPath(new URL("../src", import.meta.url)),
) {
  const bundle = buildSync({
    entryPoints: [resolve(src, "layout.tsx")],
    write: false,
    platform: "node",
    bundle: true,
    packages: "external",
  });
  const mod = {};
  new Function("exports", "module", "require", bundle.outputFiles[0].text)(
    mod,
    mod,
    createRequire(import.meta.url),
  );
  return mod.exports.groups;
}

function sample(count) {
  const nodes = {},
    edges = [];
  for (let i = 0; i < count; i++) {
    const id = "n" + i;
    nodes[id] = {
      id,
      logical_id: id,
      type: "AWS::EC2::Instance",
      state: "true",
    };
    for (let j = 1; j <= 5; j++) {
      edges.push({
        source_id: id,
        target_id: "n" + ((i + j) % count),
        kind: "DEPENDENCY",
        status: "confirmed",
      });
    }
  }
  return { nodes, edges };
}

// Count array accesses and property reads separately, outside the timed runs.
// Merely copying the edges before scanning them for every node won't pass.
export function inspect(groups, count) {
  const g = sample(count);
  let reads = 0,
    fields = 0;
  g.edges = new Proxy(
    g.edges.map(
      (edge) =>
        new Proxy(edge, {
          get(obj, key) {
            fields++;
            return obj[key];
          },
        }),
    ),
    {
      get(obj, key) {
        if (typeof key === "string" && /^\d+$/.test(key)) reads++;
        return obj[key];
      },
    },
  );
  const result = groups(g, g);
  assert.deepEqual(Object.keys(result), Object.keys(g.nodes));
  for (const path of Object.values(result))
    assert.deepEqual(path, [["Account", "AWS Account"]]);
  return { count, edges: g.edges.length, reads, fields };
}

if (import.meta.main) {
  const groups = classifier(process.argv[2]);
  for (const count of [125, 250, 500, 1000]) {
    const graph = sample(count);
    for (let i = 0; i < 4; ++i) groups(graph, graph);
    const timings = Array.from({ length: 20 }, () => {
      const start = performance.now();
      groups(graph, graph);
      return performance.now() - start;
    }).sort((a, b) => a - b);
    console.log({
      ...inspect(groups, count),
      medianMs: (timings[9] + timings[10]) / 2,
      p95Ms: timings[18],
    });
  }
}
