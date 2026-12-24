import assert from "node:assert/strict";
import test from "node:test";
import { mcpLaunch } from "../src/mcpLaunch.ts";

test("MCP startup examples use the current loopback port and never contain a credential", () => {
  assert.equal(
    mcpLaunch("9876", false),
    '"%LOCALAPPDATA%\\Programs\\ArchScope\\ArchScope-MCP.exe" --port 9876',
  );
  assert.equal(
    mcpLaunch("9876", true),
    "python -m archscope.diagram_mcp --port 9876",
  );
  for (const value of [
    "",
    "0",
    "65536",
    "8765 --otherwise",
    "8765\nuntrusted",
    "10.0.0.1",
  ]) {
    assert.equal(mcpLaunch(value, false), undefined);
    assert.equal(mcpLaunch(value, true), undefined);
  }
});
