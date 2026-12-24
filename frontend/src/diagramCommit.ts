import type { DiagramVersion } from "./DiagramWorkspace";
import type { request } from "./settings";

// A lost reply must never trigger a second apply, copy, role change or undo.
export async function commitDiagram<T extends { action_id: string }>(
  send: typeof request,
  path: string,
  method: "POST" | "PUT",
  payload: T,
) {
  try {
    return await send<DiagramVersion>(path, method, payload);
  } catch (error) {
    try {
      return await send<DiagramVersion>("diagram-actions/" + payload.action_id);
    } catch {
      throw error;
    }
  }
}
