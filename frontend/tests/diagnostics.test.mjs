import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import { diagnosticRules, explain } from "../src/diagnosticCatalog.ts";

const code = buildSync({
  stdin: {
    contents:
      'export * from "./diagnostics"; export * from "./diagnosticHistory";',
    resolveDir: fileURLToPath(new URL("../src/", import.meta.url)),
    loader: "ts",
  },
  write: false,
  bundle: true,
  platform: "node",
  format: "cjs",
}).outputFiles[0].text;
const out = {};
Function("module", "require", code)(out, createRequire(import.meta.url));
const { findings, compareFindings, filterFindings, initialFilters, groupKey } =
  out.exports;

const resource = {
  id: "root#Api",
  logical_id: "Api",
  type: "AWS::Lambda::Function",
  repository: "main",
  stack_id: "root",
  source: { template: "main/root.yaml", line: 4 },
};
const base = {
  nodes: { [resource.id]: resource },
  diagnostics: [],
  edges: [],
  code_operations: [],
  metadata: {},
  cfn: { root: { file: "root.yaml", stack_name: "Orders", fields: {} } },
};
const row = {
  code: "TF_EXPRESSION_UNRESOLVED",
  reason: "cycle",
  scope: resource.id,
  severity: "info",
};
const issue = { ...base, diagnostics: [row] };
const diff = (now, before, earlier) =>
  compareFindings(findings(now), now, before, earlier).map((x) => x.change);

test("all in-tree analysis codes have Japanese descriptions and remediation", () => {
  const { codes } = JSON.parse(
    readFileSync(
      new URL("./diagnostic-contract.json", import.meta.url),
      "utf8",
    ),
  );
  for (const code of codes)
    assert.ok(Object.hasOwn(diagnosticRules, code), code);
  for (const code of Object.keys(diagnosticRules)) {
    const { title, remedy, impact } = explain({ code });
    for (const message of [title, remedy, impact])
      assert.match(message, /[ぁ-んァ-ン一-龠]/u, code);
  }
  for (const code of ["FUTURE_CODE", "constructor", "__proto__"])
    assert.equal(explain({ code, reason: "toString" }).severity, "警告");
});

test("show the safe stack name, target and line, keeping technical IDs separate", () => {
  const item = findings(issue)[0];
  assert.equal(item.stackName, "main / Orders（root.yaml）");
  assert.equal(item.label, "Api");
  assert.match(item.location, /4 行目/);
  assert.match(item.reason, /循環/);
  assert.equal(item.service, "Lambda");
  assert.equal(
    filterFindings([item], {
      ...initialFilters,
      query: "orders api",
      service: "Lambda",
    }).length,
    1,
  );
  assert.notEqual(
    groupKey(item, "cause"),
    groupKey(
      findings({
        ...base,
        diagnostics: [{ ...row, reason: "missing_variable" }],
      })[0],
      "cause",
    ),
  );
  assert.equal(
    findings({
      ...base,
      diagnostics: [
        { code: "ROOT_SKIPPED", file: "bad.yml", scope: "rootKey" },
      ],
    })[0].label,
    "bad.yml",
  );
});

test("resolution needs comparable evidence and matching scope; recurrence needs a known gap", () => {
  assert.deepEqual(diff(issue, base), ["新規"]);
  assert.deepEqual(diff(issue, base, issue), ["再発"]);
  assert.deepEqual(diff(base, issue), ["解消"]);
  assert.deepEqual(diff(issue, issue), ["継続"]);
  assert.deepEqual(diff({ ...base, nodes: {} }, issue), ["未確認"]);
  for (const metadata of [{ partial: true }, { diagnostics_recorded: false }]) {
    assert.deepEqual(diff({ ...base, metadata }, issue), ["未確認"]);
    assert.deepEqual(diff(issue, { ...base, metadata }, issue), ["未確認"]);
  }
  const old = { ...base, diagnostics: [row, row] };
  assert.deepEqual(diff(issue, old), ["継続", "解消"]);
  const ai = { ...base, diagnostics: [{ code: "INVESTIGATION_STOPPED" }] };
  assert.deepEqual(diff(base, ai), ["未確認"]);
});
test("AWS results never cross a target or infer resolution from missing coverage", () => {
  const inventory = {
    account: "111111111111",
    region: "us-east-1",
    coverage: { [resource.type]: "complete" },
  };
  const previous = {
    ...base,
    diagnostics: [
      {
        code: "INCOMPLETE",
        kind: resource.type,
        target: "111111111111/us-east-1",
      },
    ],
  };
  assert.deepEqual(diff({ ...base, inventory }, previous), ["解消"]);
  assert.deepEqual(
    diff(
      { ...base, inventory: { ...inventory, region: "eu-west-1" } },
      previous,
    ),
    ["未確認"],
  );
  assert.deepEqual(
    diff({ ...base, inventory: { ...inventory, coverage: {} } }, previous),
    ["未確認"],
  );
});
test("a local offline export does not reconstitute diagnostic targets or AI proposals", () => {
  const offline = {
    ...base,
    diagnostics: [{ code: "UNRESOLVED_REFERENCE" }],
    references: {
      a: { source_entity: resource.id, status: "unresolved", path: "x" },
    },
  };
  const rows = findings(offline, true);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].node, undefined);
});

test("damaged optional evidence is quarantined, not an empty result", () => {
  const broken = {
    ...base,
    application: { repositories: [{ id: "repo" }] },
    references: { r: null },
  };
  assert.deepEqual(
    findings(broken).map((r) => r.d.code),
    ["DIAGNOSTIC_INVALID", "DIAGNOSTIC_INVALID"],
  );
});
test("recovery needs the provider and affected resource to match", () => {
  const failed = { ...base, diagnostics: [{ code: "BEDROCK_SKIPPED" }] };
  for (const provider of ["mock", "openai", "bedrock"]) {
    const current = { ...base, ai_usage: { provider, api_attempts: 1 } };
    assert.deepEqual(diff(current, failed), [
      provider === "bedrock" ? "解消" : "未確認",
    ]);
  }
  const ai_usage = { provider: "openai", api_attempts: 1 };
  const conflict = {
    ...base,
    ai_usage,
    investigation: { reason: "complete" },
    diagnostics: [{ code: "AI_CONFLICT", entity_id: resource.id }],
  };
  const elsewhere = {
    ...base,
    ai_usage,
    investigation: {
      reason: "complete",
      plan: [{ from: "not-in-scope", status: "checked" }],
    },
  };
  assert.deepEqual(diff(elsewhere, conflict), ["未確認"]);
  const inventory = {
    account: "111111111111",
    region: "us-east-1",
    coverage: { [resource.type]: "complete" },
  };
  const unknown = {
    ...base,
    inventory,
    comparison: [{ node: resource.id, status: "unknown" }],
    diagnostics: [{ code: "AWS_MATCH_UNKNOWN", kind: resource.type }],
  };
  const changed = {
    ...base,
    inventory,
    nodes: { other: { ...resource, id: "other" } },
    comparison: [{ node: "other", status: "present" }],
  };
  assert.deepEqual(diff(changed, unknown), ["未確認"]);
  assert.deepEqual(
    diff(
      {
        ...base,
        inventory,
        comparison: [{ node: resource.id, status: "present" }],
      },
      unknown,
    ),
    ["解消"],
  );
});
test("collapsed groups cannot keep the previous action target outside the page", () => {
  const groups = new Map([
    ["large", Array.from({ length: 50 }, (_, key) => ({ key }))],
    ["small", [{ key: 51 }]],
  ]);
  const page = (names) =>
    out.exports.diagnosticPage(groups, new Set(names), 50);
  assert.deepEqual(
    page(["large"]).page.flatMap((r) => r.buttons),
    [{ key: 51 }],
  );
  assert.equal(page([]).page.flatMap((r) => r.buttons).length, 50);
  assert.equal(page([]).hasMore, true);
  assert.equal(page(["large", "small"]).hasMore, false);
});

test("a missing reference record or different AI endpoints do not show a resolution", () => {
  const broken = { ...base, references: { r: null } };
  const original = {
    ...base,
    references: {
      r: { status: "unresolved", path: "/same", source_entity: resource.id },
    },
  };
  assert.ok(!diff(broken, original).includes("解消"));
  const ai_usage = { provider: "openai", api_attempts: 1 };
  const previous = {
    ...base,
    ai_usage,
    investigation: { reason: "complete" },
    inferred: [{ from: resource.id, to: "B", conflict: "c" }],
  };
  const now = {
    ...base,
    ai_usage,
    investigation: {
      reason: "complete",
      plan: [{ from: resource.id, to: "D", status: "checked" }],
    },
  };
  assert.deepEqual(diff(now, previous), ["未確認"]);
  assert.deepEqual(
    diff(
      {
        ...now,
        inferred: [{ ...previous.inferred[0], conflict_resolved: true }],
      },
      previous,
    ),
    ["解消"],
  );
});

test("unselected variable files and parameter owners remain unconfirmed", () => {
  const tf = {
    code: "TF_VARS_SKIPPED",
    scope: "east",
    file: "east/terraform.tfvars",
  };
  const broken = { ...base, metadata: { partial: true }, diagnostics: [tf] };
  const valid = { ...base, metadata: { tf_vars_checked: { east: [tf.file] } } };
  assert.deepEqual(diff(base, broken), ["未確認"]);
  assert.deepEqual(diff(valid, broken), ["解消"]);
  assert.deepEqual(
    diff(valid, { ...broken, diagnostics: [{ code: tf.code }] }),
    ["未確認"],
  );
  const fields = { Stage: { type: "String", required: true, choices: [] } };
  const active = { ...base, cfn: { root: { ...base.cfn.root, fields } } };
  const missing = {
    ...active,
    diagnostics: [
      {
        code: "PARAMETER_MISSING",
        entity_id: "root@parameter/Stage",
        source: { template: "root.yaml" },
      },
    ],
  };
  assert.deepEqual(diff(base, missing), ["未確認"]);
  assert.deepEqual(diff({ ...base, cfn: {} }, missing), ["未確認"]);
  assert.deepEqual(diff(active, missing), ["解消"]);
  const [finding] = findings(missing);
  assert.match(finding.label, /Stage/);
  assert.match(finding.stackName, /Orders/);
});

test("a stopped investigation requires repeated checks of its original targets", () => {
  const step = {
    action: "inspect_source",
    from: resource.id,
    to: "B",
    operation: "GetItem",
    status: "skipped",
    sites: [{ file: "f", line: 2 }],
  };
  const original = {
    ...base,
    ai_usage: { api_attempts: 1, provider: "openai" },
    investigation: { reason: "error", plan: [step] },
    diagnostics: [{ code: "INVESTIGATION_STOPPED", scope: "ValueError" }],
  };
  const retry = (changes) => ({
    ...original,
    investigation: { reason: "complete", plan: [{ ...step, ...changes }] },
    diagnostics: [],
  });
  assert.deepEqual(diff(retry({}), original), ["未確認"]);
  assert.deepEqual(diff(retry({ status: "checked", from: "A" }), original), [
    "未確認",
  ]);
  assert.deepEqual(diff(retry({ status: "checked", to: "C" }), original), [
    "未確認",
  ]);
  assert.deepEqual(diff(retry({ status: "checked" }), original), ["解消"]);
});

test("continued issues need the same module, AI conflict and reference identities", () => {
  const broken = (scope) => ({
    ...base,
    metadata: { partial: true },
    diagnostics: [
      { code: "TF_VARS_SKIPPED", scope, file: scope + "/terraform.tfvars" },
    ],
  });
  assert.deepEqual(diff(broken("east"), broken("west")), ["未確認", "未確認"]);
  assert.deepEqual(diff(broken("east"), broken("east")), ["継続"]);
  assert.ok(
    findings(broken("east"))[0].search.includes("east/terraform.tfvars"),
  );
  const unknown = { ...base, diagnostics: [{ code: "TF_VARS_SKIPPED" }] };
  assert.deepEqual(diff(unknown, unknown), ["未確認", "未確認"]);

  const conflict = (id) => ({
    ...base,
    inferred: [{ from: resource.id, to: "B", conflict: id }],
  });
  assert.deepEqual(diff(conflict("x"), conflict("y")), ["未確認", "未確認"]);
  assert.deepEqual(diff(conflict("x"), conflict("x")), ["継続"]);
  const ref = (key) => ({
    ...base,
    diagnostics: [
      {
        code: "UNRESOLVED_REFERENCE",
        entity_id: resource.id,
        path: "/x",
        issue_key: key,
      },
    ],
  });
  assert.deepEqual(diff(ref("x"), ref("y")), ["新規", "解消"]);
  assert.deepEqual(diff(ref("x"), ref("x")), ["継続"]);
  assert.deepEqual(diff(ref("x"), ref()), ["未確認", "未確認"]);
});

// A missing status can survive a legacy history read. Check rows and Plan
// instances separately: the parent status of a Plan group is a placeholder.
function awsHistory(subjects, instances, unresolved = false) {
  return {
    ...base,
    nodes: Object.fromEntries(
      ["A", "B", "C"].map((id) => [id, { ...resource, id }]),
    ),
    diagnostics: unresolved
      ? [{ code: "AWS_MATCH_UNKNOWN", kind: resource.type, issue_key: "old" }]
      : [],
    comparison: instances
      ? [
          {
            node: "A",
            status: "unknown",
            instances: subjects.map(({ node, ...item }) => ({
              tf_instance_id: node,
              ...item,
            })),
          },
        ]
      : subjects,
    inventory: {
      account: "111111111111",
      region: "ap-northeast-1",
      coverage: { [resource.type]: "complete" },
    },
  };
}

for (const instances of [false, true]) {
  const kind = instances ? "Plan instance" : "resource";
  const before = awsHistory(
    [{ node: "A", status: "unknown" }],
    instances,
    true,
  );
  test(`AWS ${kind}: only explicit completed comparisons clear a finding`, () => {
    for (const status of ["present", "changed", "not_found"]) {
      assert.deepEqual(
        diff(awsHistory([{ node: "A", status }], instances), before),
        ["解消"],
        status,
      );
    }
    for (const change of [
      { status: "unknown" },
      {},
      { status: null },
      { status: "other" },
      { status: "unpaired" },
      { status: "constructor" },
      { status: ["present"] },
      { node: "B", status: "present" },
    ]) {
      assert.deepEqual(
        diff(awsHistory([{ node: "A", ...change }], instances), before),
        ["未確認"],
        JSON.stringify(change),
      );
    }
  });

  test(`AWS ${kind}: an incomplete duplicate is not overridden by a confirmed row`, () => {
    const valid = { node: "A", status: "present" };
    for (const incomplete of [
      { node: "A" },
      { node: "A", status: "unknown" },
      { node: "A", status: "future" },
    ]) {
      for (const pair of [
        [incomplete, valid],
        [valid, incomplete],
      ]) {
        assert.deepEqual(diff(awsHistory(pair, instances), before), ["未確認"]);
      }
    }
    assert.deepEqual(diff(awsHistory([valid, valid], instances), before), [
      "解消",
    ]);
  });
  test(`AWS ${kind}: recheck every unresolved subject, even after reordering`, () => {
    const previous = awsHistory(
      [
        { node: "A", status: "unknown" },
        { node: "B", status: "unknown" },
        { node: "C", status: "present" },
      ],
      instances,
      true,
    );
    const first = { node: "B", status: "present" };
    const history = (...other) => awsHistory([first, ...other], instances);
    assert.deepEqual(diff(history(), previous), ["未確認"]);
    assert.deepEqual(
      diff(history({ node: "A", status: "unknown" }), previous),
      ["未確認"],
    );
    assert.deepEqual(
      diff(history({ node: "A", status: "changed" }), previous),
      ["解消"],
    );
  });
}

test("Plan history without a design instance ID needs the same physical ID, never just the same position", () => {
  const history = (items, issue = false) =>
    awsHistory(
      items.map(([id, status]) => ({ id, status })),
      true,
      issue,
    );
  const previous = history(
    [
      ["first", "unknown"],
      ["second", "present"],
    ],
    true,
  );
  const now = (id) => history([[id, "present"]]);
  assert.deepEqual(diff(now("first"), previous), ["解消"]);
  assert.deepEqual(diff(now("second"), previous), ["未確認"]);
  assert.deepEqual(diff(now(undefined), previous), ["未確認"]);
  assert.deepEqual(
    diff(
      history([
        ["second", "present"],
        ["first", "changed"],
      ]),
      previous,
    ),
    ["解消"],
  );
  for (const id of [undefined, null, "", "  "]) {
    assert.deepEqual(diff(now(id), history([[id, "unknown"]], true)), [
      "未確認",
    ]);
  }
  // A design ID and a physical ID from different runs are not interchangeable.
  assert.deepEqual(
    diff(awsHistory([{ node: "first", status: "present" }], true), previous),
    ["未確認"],
  );
});

test("same kind and account with different unresolved AWS resources", () => {
  const aws = (key) => ({
    ...base,
    nodes: { A: { ...resource, id: "A" }, B: { ...resource, id: "B" } },
    diagnostics: [
      { code: "AWS_MATCH_UNKNOWN", kind: resource.type, issue_key: key },
    ],
    comparison: ["A", "B"].map((node) => ({
      node,
      status: key === node ? "unknown" : "present",
    })),
    inventory: {
      account: "111111111111",
      region: "ap-northeast-1",
      coverage: { [resource.type]: "complete" },
    },
  });
  assert.deepEqual(diff(aws("A"), aws("A")), ["継続"]);
  assert.deepEqual(diff(aws("A"), aws("B")), ["新規", "解消"]);
  const anonymous = {
    ...aws("B"),
    diagnostics: [{ code: "AWS_MATCH_UNKNOWN", kind: resource.type }],
  };
  assert.deepEqual(diff(anonymous, anonymous), ["未確認", "未確認"]);
});

test("unsupported source file identities, filtered source search and localized groups", () => {
  const source = (key) => ({
    ...base,
    application: {
      repositories: [
        {
          id: "main",
          languages: [{ total: 2, unsupported: 1 }],
          unsupported_key: key,
          issues: [
            { file: "unit.test.ts", category: "excluded", reason: "テスト" },
            {
              file: key + ".go",
              category: "unsupported",
              reason: "未対応の言語・拡張子",
            },
          ],
        },
      ],
    },
  });
  assert.deepEqual(diff(source("new"), source("old")), ["新規", "解消"]);
  assert.deepEqual(diff(source("new"), source("new")), ["継続"]);
  const [row] = findings(source("new"));
  assert.equal(row.sourceIssues.length, 1);
  assert.ok(row.search.includes("new.go"));
  assert.ok(!row.search.includes("unit.test.ts"));
  assert.ok(!groupKey(row, "cause").includes("SOURCE_UNSUPPORTED"));
});

test("stack and relation lookups must be repeated before clearing a collection failure", () => {
  const kind = "AWS::CloudFormation::Stack";
  const sample = (coverage, failed) => ({
    ...base,
    diagnostics: failed
      ? [{ code: "INCOMPLETE", kind, scope: kind, reason: "partial" }]
      : [],
    inventory: {
      account: "111111111111",
      region: "ap-northeast-1",
      coverage: { [kind]: "complete", ...coverage },
    },
  });
  const initial = sample({ "stack:privateA": "partial" }, true);
  assert.deepEqual(diff(initial, initial), ["継続"]);
  assert.deepEqual(diff(sample({}), initial), ["未確認"]);
  assert.deepEqual(
    diff(sample({ "stack:privateB": "partial" }, true), initial),
    ["未確認", "未確認"],
  );
  assert.deepEqual(diff(sample({ "stack:privateA": "complete" }), initial), [
    "解消",
  ]);
  assert.deepEqual(
    diff(sample({}), sample({ ["relations:" + kind]: "partial" }, true)),
    ["未確認"],
  );
  assert.ok(!findings(initial)[0].search.includes("privatea"));
});
