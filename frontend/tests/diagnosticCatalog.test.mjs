import { readFileSync } from "node:fs";
import test from "node:test";
import assert from "node:assert/strict";
import { diagnosticRules, explain, reasons } from "../src/diagnosticCatalog.ts";

const contract = JSON.parse(
  readFileSync(new URL("./diagnostic-contract.json", import.meta.url), "utf8"),
);
test("Terraform, CLI and permitted MCP diagnostics have matching explanations", () => {
  for (const key of contract.terraform) {
    assert.ok(Object.hasOwn(reasons, key), key);
    assert.match(
      explain({ code: "TF_EXPRESSION_UNRESOLVED", reason: key }).reason,
      /[ぁ-んァ-ン一-龠]/,
    );
  }
  for (const key of contract.cli)
    assert.ok(Object.hasOwn(reasons, key), key);
  for (const [code, { severity }] of Object.entries(contract.mcp)) {
    if (!["UNRESOLVED_REFERENCE", "AMBIGUOUS_REFERENCE"].includes(code))
      assert.ok(Object.hasOwn(diagnosticRules, code), code);
    const tier = { important: "重要", warning: "警告", info: "情報" }[severity];
    // Feed the producer's severity, not the value we are checking against.
    // UNSUPPORTED_RESOURCE_TYPE is emitted by the pinned IaC dependency.
    const levels = contract.emitted[code] ??
      (code === "UNSUPPORTED_RESOURCE_TYPE" ? ["info"] : [undefined]);
    for (const level of levels)
      assert.equal(explain({ code, severity: level }).severity, tier, code);
  }
});
test("MCP allows specific summaries independently of UI explanations", () => {
  assert.deepEqual(contract.mcp.TF_EXPRESSION_UNRESOLVED, {
    area: "terraform",
    severity: "info",
    reason: "unresolved",
  });
  assert.equal(contract.mcpTerraform.missing_variable, "missing_input");
  assert.equal(contract.mcpTerraform.cycle, "cycle");
  for (const code of ["AWS_MATCH_UNKNOWN", "REPOSITORY_SKIPPED"]) {
    assert.ok(Object.hasOwn(diagnosticRules, code));
    assert.ok(!Object.hasOwn(contract.mcp, code));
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
