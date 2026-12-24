// Synthetic order processing, system Lv.2. Optional timing is opt-in. Set
// ARCHSCOPE_BENCH_PYTHON to the ArchScope Python interpreter to include transfer().
// No UI participant, external agent, browser paint, or network latency is timed.
import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";
import { clear } from "../src/editModel.ts";

const src = fileURLToPath(new URL("../src", import.meta.url));
const built = buildSync({
  stdin: {
    contents:
      'export * from "./diagramScene"; export {prepareView} from "./viewModel"',
    resolveDir: src,
  },
  bundle: true,
  write: false,
  platform: "node",
  packages: "external",
});
const loaded = {};
new Function("exports", "module", "require", built.outputFiles[0].text)(
  loaded,
  loaded,
  createRequire(import.meta.url),
);
const { sceneFor, previewOperations, prepareView } = loaded.exports;
const options = {
  diagram: true,
  repository: "",
  stack: "",
  stacks: true,
  inactive: false,
  mode: 0,
  depth: 2,
  selection: "",
  inferred: true,
  dep: false,
  edit: clear,
  filter: { query: "", types: [], ids: [] },
  nearby: false,
};
const sample = (id, type) => ({
  id,
  type,
  logical_id: ["shared", "staging"].includes(id) ? "Orders" : id,
  state: "true",
  repository: id === "staging" ? "test" : "prod",
  source: { template: "sample.ts", line: 1 },
});

function scenario(added) {
  const types = {
    screen: "AWS::ApiGateway::RestApi",
    api: "AWS::ApiGatewayV2::Api",
    handler: "AWS::Lambda::Function",
    batch: "AWS::Batch::JobDefinition",
    shared: "CI::Endpoint::DB",
    staging: "CI::Endpoint::DB",
    queue: "AWS::SQS::Queue",
    ...(added ? { worker: "AWS::Lambda::Function" } : {}),
  };
  const nodes = Object.fromEntries(
    Object.entries(types).map(([id, type]) => [id, sample(id, type)]),
  );
  const edges = [
    ["screen", "handler", "APP_CALL"],
    ["api", "handler", "APP_CALL"],
    ["handler", "shared", "APP_STORAGE"],
    ["batch", "shared", "APP_STORAGE"],
    ...(added ? [["queue", "worker", "EVENT"]] : []),
  ].map(([source_id, target_id, kind], i) => ({
    source_id,
    target_id,
    kind,
    status: "conditional",
    evidence_sites: [{ template: "sample.ts", line: i + 2 }],
  }));
  const unresolved = {
    node: "shared",
    kind: "database",
    status: "unresolved",
    reason: "物理接続先は未確認",
    label: "Orders",
    file: "sample.ts",
    repository: "prod",
    line: 4,
  };
  return {
    metadata: { partial: false },
    nodes,
    edges,
    code_operations: [],
    diagnostics: [],
    inferred: [
      {
        from: "handler",
        to: "queue",
        operation: "send",
        file: "sample.ts",
        line: 12,
      },
    ],
    application: {
      version: 1,
      flows: [
        {
          id: "item",
          method: "GET",
          path: "/orders",
          status: "unresolved",
          steps: [unresolved],
        },
      ],
    },
  };
}
const initial = scenario(false),
  reanalysis = scenario(true);

// Task: keep the logical table and the inferred queue pinned, and leave a clear
// vertical gap (one 40 px keyboard step beyond the original 68 px) between entries.
const task = [
  { kind: "pin", ids: ["shared"] },
  { kind: "move", ids: ["screen"], dx: 0, dy: 40 },
  { kind: "pin", ids: ["queue"] },
];
const targets = task.flatMap((op) => op.ids);
const modes = ["automatic", "manual", "agentMock"];

function verify(graph, scene, adjusted) {
  const {
    layout: { pos, w, h, frames },
    lines,
    metrics,
  } = scene;
  assert.deepEqual(Object.keys(pos).sort(), Object.keys(graph.nodes).sort());
  assert.equal(lines.length, graph.edges.length + 1);
  for (const { source_id, target_id, kind, evidence_sites } of graph.edges) {
    const link = lines.find((l) => l.a === source_id && l.b === target_id);
    assert.equal(link.kind, kind);
    assert.equal(link.conditional, true);
    assert.equal(link.evidence, "sample.ts:" + evidence_sites[0].line);
  }
  assert(!lines.some((l) => l.a === "staging" || l.b === "staging"));
  const paths = [
    ["screen", "handler", "shared"],
    ["api", "handler", "shared"],
    ["batch", "shared"],
  ].filter((path) =>
    path
      .slice(1)
      .every((target, i) =>
        lines.some(
          (l) =>
            l.a === path[i] &&
            l.b === target &&
            l.conditional &&
            !l.inferred &&
            l.evidence,
        ),
      ),
  ).length;
  assert.equal(paths, 3);
  const inferred = lines.filter((l) => l.inferred);
  assert.deepEqual(
    inferred.map((l) => [l.a, l.b, l.sourceLocation]),
    [["handler", "queue", "sample.ts:12"]],
  );
  const db = scene.graph.application.flows[0].steps[0];
  assert.equal(db.status, "unresolved");
  assert.equal(db.reason, "物理接続先は未確認");
  const fits = (p, f) =>
    p.x >= f.x && p.y >= f.y && p.x + 200 <= f.x + f.w && p.y + 86 <= f.y + f.h;
  const outOfBounds = Object.values(pos).filter(
    (p) =>
      !fits(p, { x: 0, y: 0, w, h }) ||
      (frames.length && !frames.some((f) => fits(p, f))),
  ).length;
  assert.equal(outOfBounds, 0);
  assert.equal(metrics.overlaps, 0);
  assert.notEqual(metrics.crossings, null);
  const gap = Math.abs(pos.screen.y - pos.api.y) - 86;
  if (adjusted) {
    assert(gap >= 108);
    for (const id of targets)
      assert.deepEqual(pos[id], scene.edit.levels[2][id]);
  }
  return {
    ...metrics,
    outOfBounds,
    gap,
    paths,
    unresolved: scene.graph.application.flows.filter(
      (flow) => flow.status === "unresolved",
    ).length,
    inferred: inferred.length,
  };
}

async function run(graph, mode, carry) {
  const start = performance.now();
  const adjusted = mode !== "automatic";
  const before = await sceneFor(
    graph,
    options,
    adjusted && carry ? carry : clear,
  );
  const operations = adjusted
    ? task.filter((op) => !carry?.levels[2][op.ids[0]])
    : [];
  // Each individual manual edit refreshes the preview. A mock agent submits
  // the same permitted operations in one proposal. No selection time is assumed.
  const batches =
    mode === "manual"
      ? operations.map((_, i) => operations.slice(0, i + 1))
      : operations.length
        ? [operations]
        : [];
  let scene = before;
  for (const batch of batches) {
    ({ scene } = await previewOperations(
      graph,
      options,
      before,
      targets,
      batch,
    ));
  }
  const ms = performance.now() - start;
  return {
    scene,
    ms,
    stats: {
      ...verify(graph, scene, adjusted),
      operations: operations.length,
      previews: batches.length,
      retained: adjusted && carry ? Object.keys(carry.levels[2]).length : 0,
    },
  };
}

test("automatic, manual and mock proposals retain both entry paths, the nightly writer and uncertainty", async () => {
  for (const graph of [initial, reanalysis]) {
    const results = [];
    for (const mode of modes) results.push(await run(graph, mode));
    assert.deepEqual(results[1].scene.layout, results[2].scene.layout);
    assert.deepEqual(results[1].scene.edit, results[2].scene.edit);
  }
});

test("the 249/250/251 overview boundary keeps source edges available for drill-down", () => {
  for (const size of [249, 250, 251]) {
    const graph = scenario(false);
    for (let i = 7; i < size; i++)
      graph.nodes["service" + i] = sample("service" + i, "AWS::SQS::Queue");
    const view = prepareView(graph, options);
    assert.equal(view.filtered.summary, size > 250);
    if (size > 250)
      assert.equal(Object.values(view.members).flat().length, size);
    assert.equal(view.edited.lines.length, 5);
    const focus = prepareView(graph, {
      ...options,
      filter: { ...options.filter, ids: ["handler", "shared"] },
    });
    assert(
      focus.lines.some(
        (l) =>
          l.a === "handler" && l.b === "shared" && l.evidence === "sample.ts:4",
      ),
    );
  }
});

const python = process.env.ARCHSCOPE_BENCH_PYTHON;
if (python)
  test("record render and transfer costs on the actual synthetic reanalysis", async (t) => {
    const runs = 9;
    const { scene } = await run(initial, "manual");
    const notes = {
      roles: {},
      intents: [{ level: 2, targets, operations: task }],
    };
    const script = [
      "import json,sys,statistics,time",
      "sys.path.insert(0,'src')",
      "from archscope.diagram_transfer import transfer",
      "count,args=json.load(sys.stdin)",
      "times=[]",
      "for _ in range(count+1):",
      "    start=time.perf_counter_ns()",
      "    edit,notes=transfer(*args)",
      "    times.append((time.perf_counter_ns()-start)/1e6)",
      "print(json.dumps([edit,notes['changes'],statistics.median(times[1:])]))",
    ].join("\n");
    const [carry, changes, transferMs] = JSON.parse(
      execFileSync(python, ["-X", "utf8", "-B", "-c", script], {
        cwd: fileURLToPath(new URL("../../", import.meta.url)),
        encoding: "utf8",
        input: JSON.stringify([runs, [initial, reanalysis, scene.edit, notes]]),
        env: {
          ...process.env,
          AWS_EC2_METADATA_DISABLED: "true",
          AWS_CONFIG_FILE: "NUL",
          AWS_SHARED_CREDENTIALS_FILE: "NUL",
        },
      }),
    );
    assert.deepEqual(Object.keys(carry.levels[2]).sort(), ["screen", "shared"]);
    assert.deepEqual(
      changes
        .filter((c) => c.status !== "applied")
        .map((c) => c.id)
        .sort(),
      ["queue", "worker"],
    );
    t.diagnostic(
      JSON.stringify({
        runs,
        warmup: 1,
        level: 2,
        participants: 0,
        transferMs,
        review: 2,
      }),
    );
    for (const graph of [initial, reanalysis]) {
      const next = graph === reanalysis;
      const timings = modes.map(() => []);
      const stats = [];
      for (let i = 0; i <= runs; i++) {
        for (let j = 0; j < modes.length; j++) {
          const k = (i + j) % modes.length;
          const result = await run(graph, modes[k], next ? carry : undefined);
          if (i) timings[k].push(result.ms);
          stats[k] = result.stats;
        }
      }
      modes.forEach((mode, k) =>
        t.diagnostic(
          JSON.stringify({
            mode,
            reanalysis: next,
            ...stats[k],
            medianMs: timings[k].sort((a, b) => a - b)[Math.floor(runs / 2)],
          }),
        ),
      );
    }
  });
