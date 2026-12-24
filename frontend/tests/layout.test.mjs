import test from "node:test";
import assert from "node:assert/strict";
import ELK from "elkjs/lib/elk.bundled.js";
import { buildSync } from "esbuild";
import { createContext, runInContext } from "node:vm";
import { fileURLToPath } from "node:url";
import { renderHtml } from "../src/standalone.ts";
test("operation flows from left to right", async () => {
  const graph = await new ELK().layout({
    id: "root",
    layoutOptions: { "elk.algorithm": "layered", "elk.direction": "RIGHT" },
    children: ["lambda", "table"].map((id) => ({ id, width: 180, height: 82 })),
    edges: [{ id: "op", sources: ["lambda"], targets: ["table"] }],
  });
  assert.ok(graph.children[0].x + 180 <= graph.children[1].x);
  assert.ok(graph.edges[0].sections.length);
});

test("the offline bundle handles first and repeated layouts without another file", async () => {
  const bundle = buildSync({
    entryPoints: [fileURLToPath(new URL("../src/layout.tsx", import.meta.url))],
    write: false,
    bundle: true,
    minify: true,
    platform: "browser",
    format: "iife",
    globalName: "LayoutTest",
    metafile: true,
  });
  assert.equal(bundle.outputFiles.length, 1);
  assert.deepEqual(Object.values(bundle.metafile.outputs)[0].imports, []);
  const js = bundle.outputFiles[0].text;
  const graph = {
    nodes: {
      a: { id: "a", logical_id: "Job", type: "AWS::Lambda::Function" },
      b: { id: "b", logical_id: "Table", type: "AWS::DynamoDB::Table" },
    },
    edges: [],
    code_operations: [],
    diagnostics: [],
  };
  const html = renderHtml({ graph, dark: false }, js, "body{}");
  const ctx = createContext({ setTimeout, clearTimeout, console, performance });
  runInContext(
    "globalThis.self = globalThis; globalThis.window = globalThis; globalThis.document = {};",
    ctx,
  );
  runInContext(html.match(/id="archscope-viewer">(.+?)<\/script>/s)[1], ctx);
  ctx.saved = html.match(/id="archscope-snapshot">(.+?)<\/script>/s)[1];
  for (let i = 0; i < 2; i++) {
    // ELK expects arrays created in the same JavaScript realm as the viewer.
    const layout = await runInContext(
      'LayoutTest.arrange(LayoutTest.groups(JSON.parse(saved).graph), [{a:"a", b:"b", label:"PutItem"}])',
      ctx,
    );
    assert.ok(layout.pos.a.x < layout.pos.b.x);
    assert.equal(layout.paths.length, 1);
  }
});
