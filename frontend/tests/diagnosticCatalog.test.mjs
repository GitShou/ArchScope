import { readFileSync } from "node:fs";
import test from "node:test";
import assert from "node:assert/strict";
import { diagnosticRules, explain, reasons } from "../src/diagnosticCatalog.ts";

const py = (name) =>
  readFileSync(
    new URL("../../src/archscope/" + name + ".py", import.meta.url),
    "utf8",
  );

test("Terraform evaluation, authentication and MCP classifiers have Japanese explanations", () => {
  const codes = new Set([
    "missing_local",
    "missing_output",
    "missing_variable",
    "invalid_iterator",
  ]);
  for (const mod of ["tf_expressions", "tf_static"]) {
    for (const [, reason] of py(mod).matchAll(
      /\b(?:unknown|Unknown)\(\s*"([a-z_]+)"(?!\s*\+)/g,
    ))
      codes.add(reason);
  }
  const mcp = py("diagram_diagnostics");
  const tf = mcp.split("_TF_REASONS = {")[1].split("}")[0];
  for (const [, reason] of tf.matchAll(/"([a-z_]+)":/g)) codes.add(reason);
  for (const key of codes) {
    assert.ok(Object.hasOwn(reasons, key), key);
    assert.match(
      explain({ code: "TF_EXPRESSION_UNRESOLVED", reason: key }).reason,
      /[ぁ-んァ-ン一-龠]/,
    );
  }
  assert.ok(codes.size > 15);
  const cli = py("aws_cli").split("_MESSAGES = {")[1].split("}")[0];
  const failures = [...cli.matchAll(/"([a-z_]+)":/g)];
  assert.ok(failures.length >= 10);
  for (const [, reason] of failures)
    assert.ok(Object.hasOwn(reasons, reason), reason);
  const rules = [
    ...mcp.matchAll(
      /"([A-Z_]+)": \("[a-z]+", "(warning|important|info)", "([a-z_]+)"\)/g,
    ),
  ];
  assert.ok(rules.length >= 18);
  for (const [, code, severity] of rules) {
    if (!["UNRESOLVED_REFERENCE", "AMBIGUOUS_REFERENCE"].includes(code))
      assert.ok(Object.hasOwn(diagnosticRules, code), code);
    const tier = { important: "重要", warning: "警告", info: "情報" }[severity];
    assert.equal(explain({ code, severity }).severity, tier, code);
  }
});
test("generic fallback never prompts for a secret or confuses unknown references with collection", () => {
  const advice = (reason) =>
    explain({ code: "TF_EXPRESSION_UNRESOLVED", reason });
  assert.match(advice("sensitive_variable").remedy, /秘密値は入力せず/);
  assert.match(advice("invalid_index").remedy, /添字/);
  assert.notEqual(
    advice("unresolved_symbol").action,
    advice("missing_variable").action,
  );
  assert.match(
    explain({ code: "REFERENCE_UNRESOLVED", reason: "unknown" }).reason,
    /参照先/,
  );
});
