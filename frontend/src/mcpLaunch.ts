// A launch example for a local stdio client. Never include keys, paths or
// commands derived from a project, an agent or a selected diagram.
export function mcpLaunch(port: string, python: boolean) {
  if (!/^[1-9]\d{0,4}$/.test(port) || Number(port) > 65535) return;
  const entry = python
    ? "python -m archscope.diagram_mcp"
    : '"%LOCALAPPDATA%\\Programs\\ArchScope\\ArchScope-MCP.exe"';
  return entry + " --port " + port;
}
