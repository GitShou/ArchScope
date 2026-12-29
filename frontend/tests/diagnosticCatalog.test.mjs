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
  for (const [code, severity] of Object.entries(contract.mcp)) {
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
