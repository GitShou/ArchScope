import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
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
  const dir = new URL("../../src/archscope/", import.meta.url);
  const codes = new Set([
    "BEDROCK_SKIPPED",
    "OPENAI_SKIPPED",
    "CODEX_SKIPPED",
    "INCOMPLETE",
    "AWS_MATCH_UNKNOWN",
    "AWS_COVERAGE_MISSING",
    "CFN_DYNAMIC_AMBIGUOUS",
    "CFN_DYNAMIC_UNRESOLVED",
    "CFN_STARTUP_AMBIGUOUS",
    "CFN_STARTUP_UNRESOLVED",
  ]);
  for (const file of readdirSync(dir)) {
    if (
      !file.endsWith(".py") ||
      ["job_journal.py", "jobs.py", "ci_cloud.py"].includes(file)
    )
      continue;
    for (const match of readFileSync(new URL(file, dir), "utf8").matchAll(
      /"code":\s*"([A-Z_]+)"/g,
    ))
      codes.add(match[1]);
  }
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
