import test from "node:test";
import assert from "node:assert/strict";
import { buildSync } from "esbuild";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { project, drawio } from "../src/share.ts";
import { sharedSnapshot, renderHtml } from "../src/standalone.ts";

const built = buildSync({
  stdin: {
    contents:
      'export {DiagramReview,withRoles} from "./NamedDiagrams"; export {DiagramSharing} from "./DiagramSharing"',
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)),
  },
  bundle: true,
  write: false,
  platform: "node",
  packages: "external",
  loader: { ".css": "empty" },
});
const module = {};
new Function("module", "require", built.outputFiles[0].text)(
  module,
  createRequire(import.meta.url),
);
const { DiagramReview, DiagramSharing, withRoles } = module.exports;

test("another diagram and an unaccepted role preview leave no traces in shared outputs", () => {
  const node = {
    id: "a",
    logical_id: "Storage",
    type: "AWS::S3::Bucket",
    annotation: { label: "hidden-annotation", note: "hidden-note" },
  };
  const initial = { graph: { nodes: { a: node } } };
  const first = withRoles(initial, { a: "hidden-role" });
  const draft = withRoles(first, { a: "hidden-draft" });
  assert.equal(initial.graph.nodes.a.annotation.label, "hidden-annotation");
  assert.equal(first.graph.nodes.a.annotation.label, "hidden-role");
  assert.equal(draft.graph.nodes.a.annotation.label, "hidden-draft");
  for (const source of [initial, first, draft]) {
    for (const level of ["team", "external", "public"]) {
      const projection = project(Object.values(source.graph.nodes), [], level);
      const html = renderHtml(
        sharedSnapshot(projection, false),
        "void 0",
        "body{}",
      );
      const xml = drawio(projection, [{ x: 0, y: 0 }]);
      assert.doesNotMatch(JSON.stringify(projection) + html + xml, /hidden-/);
    }
  }
});

test("transfer review summarizes statuses and renders only the first page of unresolved items", () => {
  const changes = Array.from({ length: 26 }, (_, i) => ({
    id: "old-" + i,
    status: "split",
    reason: "分割候補があります",
    candidates: ["a", "b"],
  }));
  changes.push({
    id: "tag-hidden",
    status: "applied",
    reason: "適用済み",
    candidates: [],
  });
  const html = renderToStaticMarkup(
    createElement(DiagramReview, { changes, label: (id) => id }),
  );
  assert.match(html, /要確認 26 件 ・ 引き継ぎ済み 1 件/);
  assert.match(html, /分割候補（26）/);
  assert.match(html, /候補　a、b/);
  assert.match(html, /old-24/);
  assert.match(html, /次へ/);
  assert.doesNotMatch(html, /old-25|tag-hidden/);
});

test("MCP panel discloses scope and exclusions before sharing without showing note or diagram contents", () => {
  const before = {
    graph: {
      nodes: {
        a: { type: "AWS::S3::Bucket", annotation: { note: "private-note" } },
      },
    },
    lines: [],
    layout: { pos: { a: { x: 12, y: 10 }, other: { x: 270, y: 10 } } },
    edit: { levels: { 2: { a: { x: 12, y: 10 } } } },
  };
  const html = renderToStaticMarkup(
    createElement(DiagramSharing, {
      before,
      ids: ["a"],
      version: { name: "private-title", roles: { a: "private-role" } },
    }),
  );
  assert.match(html, /カード 1 件（固定 1 件）/);
  assert.match(html, /選択外のカード 1 件は件数のみ/);
  assert.match(html, /今回だけ、選択したカードの診断要約も共有する/);
  assert.match(html, /原文・ファイル名・パス/);
  assert.match(html, /type="checkbox"/);
  assert.doesNotMatch(html, /type="checkbox"[^>]*checked/);
  assert.match(html, /選択範囲を共有/);
  assert.match(html, /手動で図の調整を続けられます/);
  assert.match(html, /Windows ポータブル版/);
  assert.match(html, /絶対パス/);
  assert.match(html, /\.\\ArchScope\.exe --mcp --port 8765/);
  assert.doesNotMatch(html, /ArchScopeSetup|ArchScope-MCP\.exe|LOCALAPPDATA/);
  assert.match(html, /起動例をコピー/);
  assert.match(html, /Python ソース版/);
  assert.doesNotMatch(html, /private-|MCP 一時キー|共有を解除/);
});
