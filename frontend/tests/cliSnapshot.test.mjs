import assert from "node:assert/strict";
import test, { after } from "node:test";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { buildSync } from "esbuild";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const bundled = buildSync({
  entryPoints: [fileURLToPath(new URL("../cli.mjs", import.meta.url))],
  platform: "node",
  bundle: true,
  minify: true,
  write: false,
}).outputFiles[0].text;
const directory = mkdtempSync(join(tmpdir(), "archscope-cli-"));
const entry = join(directory, "cliSnapshot.js");
writeFileSync(entry, bundled);
after(() => rmSync(directory, { recursive: true }));

const node = (id, type, repository = "private-repo") => ({
  id,
  type,
  logical_id: id,
  repository,
  source: { template: "private-source.yaml", line: 1 },
});
const input = {
  script: "/*viewer*/",
  css: "body{}",
  mode: 0,
  depth: 4,
  level: "team",
  graph: {
    nodes: {
      Worker: node("Worker", "AWS::Lambda::Function"),
      Bucket: node("Bucket", "AWS::S3::Bucket"),
      Internal: node("Internal", "AWS::SSM::Parameter"),
      Different: node("Different", "AWS::IAM::Role", "elsewhere"),
    },
    edges: [
      {
        source_id: "Worker",
        target_id: "Bucket",
        kind: "TRAFFIC",
        status: "confirmed",
      },
    ],
    code_operations: [],
    diagnostics: [],
    inventory: { items: [{ id: "private-inventory-id" }] },
  },
  repository: "private-repo",
  edit: {
    pins: { Worker: { x: 18, y: 42 }, Internal: { x: 32, y: 54 } },
    hidden: ["Internal"],
    added: [],
    muted: [],
  },
  roles: { Worker: "担当役割</script>" },
};

function render(options = {}) {
  const result = spawnSync(process.execPath, ["--no-addons", entry], {
    input: JSON.stringify({ ...input, ...options }),
    encoding: "utf8",
  });
  assert.equal(result.status, 0, result.stderr);
  const raw = result.stdout;
  assert.match(raw, /connect-src 'none'/);
  assert(!raw.includes("private-inventory-id"));
  const data = JSON.parse(
    raw.match(/id="archscope-snapshot">(.+?)<\/script>/)[1],
  );
  return { data, raw };
}

test("CLI builds the Web viewer, preserving local diagram layout and escaping names", () => {
  const { data, raw } = render({ level: "local", mode: 1, depth: 2 });
  assert.equal(data.view.mode, 1);
  assert.equal(data.view.depth, 2);
  assert.deepEqual(data.view.edit, input.edit);
  assert.equal(data.graph.nodes.Worker.annotation.label, input.roles.Worker);
  assert(!raw.includes(input.roles.Worker));
  assert.equal(data.graph.nodes.Bucket.source.template, "private-source.yaml");
  assert(!data.sharedLinks);
});

test("the three shared levels retain only projected nodes, links and remapped coordinates", () => {
  for (const level of ["team", "external", "public"]) {
    const { data, raw } = render({ level });
    assert.doesNotMatch(raw, /private-|Internal|Different|担当役割|elsewhere/);
    assert.equal(Object.keys(data.graph.nodes).length, 2);
    assert.equal(data.sharedLinks.length, 1);
    assert.deepEqual(data.view.edit.pins, { n1: { x: 18, y: 42 } });
    assert.equal(raw.includes("Worker"), level === "team");
    assert.equal(
      data.graph.nodes.n1.logical_id,
      level === "team"
        ? "Worker"
        : level === "external"
          ? "Lambda-1"
          : "Lambda",
    );
  }
});

test("a shared Lv.2 projection starts intact with both same-service peers and their pins", () => {
  const graph = {
    ...input.graph,
    nodes: {
      ...input.graph.nodes,
      Bucket: node("Bucket", "AWS::Lambda::Function"),
    },
    metadata: { partial: true, notes: "private-message" },
  };
  const edit = { ...input.edit, levels: { 2: { Bucket: { x: 51, y: 83 } } } };
  const { data, raw } = render({
    graph,
    edit,
    mode: 1,
    depth: 2,
    level: "external",
  });
  assert.equal(data.view.depth, 4);
  assert.equal(data.view.mode, 0);
  assert.equal(data.sharedLinks.length, 1);
  assert.deepEqual(data.view.edit.pins, { n2: { x: 51, y: 83 } });
  assert.deepEqual(data.graph.metadata, { partial: true });
  assert.doesNotMatch(
    raw,
    /Worker|Internal|Different|担当役割|elsewhere|private-/,
  );
});

test("no first-account fallback for saved AWS differences", () => {
  const graph = {
    ...input.graph,
    targets: [
      { comparison: [{ node: "Bucket", status: "changed", changes: {} }] },
      { comparison: [] },
    ],
  };
  for (const level of ["local", "external"]) {
    const result = spawnSync(process.execPath, ["--no-addons", entry], {
      input: JSON.stringify({ ...input, graph, mode: 9, level }),
      encoding: "utf8",
    });
    assert.notEqual(result.status, 0);
    assert.equal(result.stdout, "");
  }
});
