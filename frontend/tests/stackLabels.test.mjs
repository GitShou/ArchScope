import assert from "node:assert/strict";
import test from "node:test";
import {
  graphStacks,
  resourceContext,
  stackCaption,
  templateCaption,
} from "../src/stackLabels.ts";
import { localGraph, sharedSnapshot } from "../src/standalone.ts";

const root = "R4_main__cfn0123456789ab";
const nested = root + "/Frontend/Store";
const schema = {
  file: "infra/app.yml",
  stack_name: "example-prod",
  fields: {},
  children: { [nested]: { file: "db.yml", fields: {} } },
};
function fixture() {
  const nodes = Object.fromEntries(
    [
      [root, "infra/app.yml"],
      [nested, "db.yml"],
    ].map(([stack_id, file]) => {
      const id = stack_id + "#Item";
      return [
        id,
        {
          id,
          stack_id,
          logical_id: "Item",
          type: "AWS::S3::Bucket",
          repository: "main",
          source: { template: "main/" + file },
        },
      ];
    }),
  );
  return {
    nodes,
    cfn: { [root]: schema },
    edges: [],
    diagnostics: [],
    code_operations: [],
  };
}

test("show the root, the logical chain and the child template without changing a stack key", () => {
  const { labels, choices } = graphStacks(fixture());
  assert.equal(labels.get(root), "main / example-prod（infra/app.yml）");
  assert.equal(
    labels.get(nested),
    "main / example-prod（infra/app.yml） › Frontend › Store ・ db.yml",
  );
  assert.equal(
    new Map(choices).get(nested),
    "Store ・ db.yml ← main / example-prod（infra/app.yml） › Frontend",
  );
  assert.equal(
    stackCaption(nested, {
      root_file: "app.yml",
      file: "db.yml",
      stack_name: "test-store",
    }),
    "app.yml › Frontend › Store ・ test-store（db.yml）",
  );
});

test("re-matched template names take precedence over historical child files and retain their repository", () => {
  const { repositories } = graphStacks(fixture());
  const current = {
    [root]: schema,
    [nested]: { file: "replacement.yml", fields: {} },
  };
  assert.equal(
    templateCaption(nested, current, repositories),
    "main / example-prod（infra/app.yml） › Frontend › Store ・ replacement.yml",
  );
});

test("old analyses and offline snapshots use existing paths without adding names to exports", () => {
  const graph = fixture();
  const local = localGraph(graph);
  const { labels } = graphStacks(local);
  assert.equal(labels.get(root), "main / infra/app.yml");
  assert.equal(
    labels.get(nested),
    "main / infra/app.yml › Frontend › Store ・ db.yml",
  );
  assert.doesNotMatch(JSON.stringify(local), /example-prod/);
  const shared = sharedSnapshot(
    {
      nodes: [{ ...graph.nodes[root + "#Item"], id: "r1", name: "Storage" }],
      edges: [],
    },
    false,
  );
  assert.equal(graphStacks(shared.graph).labels.size, 0);
  assert.doesNotMatch(
    JSON.stringify(shared),
    /example-prod|app\.yml|cfn0123456789ab/,
  );
});

test("other providers keep their repository and scope in mixed analyses", () => {
  const g = fixture();
  const node = {
    id: "tf#item",
    stack_id: "R4_docs__tf0123",
    repository: "docs",
    source: { template: "docs/main.tf" },
  };
  g.nodes[node.id] = node;
  const { labels } = graphStacks(g);
  assert.equal(labels.has(node.stack_id), false);
  assert.equal(resourceContext(node, labels), "docs / tf0123");
  assert.equal(resourceContext({ repository: "app" }, labels), "app");
  assert.equal(graphStacks().labels.size, 0);
});
