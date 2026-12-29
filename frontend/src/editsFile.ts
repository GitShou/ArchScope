import type { Edit } from "./editModel";
function valid(value: unknown): asserts value {
  if (!value) throw Error("形式が正しくありません");
}
function object(v: unknown) {
  valid(v && typeof v === "object" && !Array.isArray(v));
  return v as Record<string, unknown>;
}
function text(v: unknown, max: number) {
  valid(typeof v === "string" && v.length && v.length <= max);
  return v as string;
}
function identifier(v: unknown) {
  const id = text(v, 1024);
  valid(!["__proto__", "prototype", "constructor"].includes(id));
  return id;
}
function list(v: unknown) {
  valid(Array.isArray(v) && v.length <= 20000);
  return v as unknown[];
}
function pins(v: unknown) {
  return Object.fromEntries(
    Object.entries(object(v)).map(([id, point]) => {
      const { x, y } = object(point);
      valid(
        typeof x === "number" &&
          Number.isFinite(x) &&
          typeof y === "number" &&
          Number.isFinite(y),
      );
      return [identifier(id), { x: x as number, y: y as number }];
    }),
  );
}
export function restore(raw: string): Edit {
  valid(raw.length <= 2000000);
  const envelope = object(JSON.parse(raw));
  valid(envelope.format === "archscope-edits" && envelope.version === 1);
  return parseEdit(object(envelope.edit));
}

export function restoreStored(raw: string): Edit {
  return parseEdit(object(JSON.parse(raw)));
}

// Only issue a writer after the existing value has been read and validated.
export function openEditStore(
  scope: string,
  storage: Pick<Storage, "getItem" | "setItem"> = localStorage,
) {
  let raw = storage.getItem(scope);
  return {
    scope,
    data: raw === null ? undefined : restoreStored(raw),
    save(value: Edit) {
      const next = JSON.stringify(parseEdit(value));
      // Do not replace another tab's edits (or a deletion) with our stale view.
      if (storage.getItem(scope) !== raw)
        throw Error("保存済みの編集が変更されました");
      storage.setItem(scope, next);
      raw = next;
    },
  };
}

function parseEdit(d: Record<string, unknown>): Edit {
  return {
    pins: pins(d.pins),
    levels: Object.fromEntries(
      Object.entries(object(d.levels ?? {})).map(([k, v]) => {
        valid(["1", "2", "3"].includes(k));
        return [k, pins(v)];
      }),
    ),
    external: Object.fromEntries(
      Object.entries(object(d.external ?? {})).map(([id, name]) => {
        valid(/^manual-[a-f0-9-]+$/.test(id));
        return [id, text(name, 60)];
      }),
    ),
    hidden: list(d.hidden).map(identifier),
    muted: list(d.muted).map((v) => text(v, 8192)),
    added: list(d.added).map((v) => {
      const { a, b, label } = object(v);
      valid(a !== b && label === "手動");
      return { a: identifier(a), b: identifier(b), label: "手動" };
    }),
    groups: list(d.groups ?? []).map((v) => {
      const { id, name, members, closed } = object(v);
      const groupId = identifier(id);
      valid(/^group-[a-f0-9-]+$/.test(groupId) && typeof closed === "boolean");
      return {
        id: groupId,
        name: text(name, 40),
        members: list(members).map(identifier),
        closed: closed as boolean,
      };
    }),
  };
}
export function serialize(edit: Edit) {
  return JSON.stringify({ format: "archscope-edits", version: 1, edit });
}

type EditState =
  | "loading"
  | "ready"
  | "saving"
  | "legacy_failed"
  | "load_failed"
  | "write_failed";
type EditRequest = (
  path: string,
  method: string,
  payload?: unknown,
) => Promise<unknown>;

// A writer belongs to one view, never to the currently selected tab. Only
// acknowledged revisions can be used for the next write. A lost response is
// ambiguous, so stop and keep the most recent draft available for export.
export function openProjectEdits(
  scope: string,
  request: EditRequest,
  browser: () => Edit | undefined,
  changed: () => void,
) {
  const [format, view_key, mode, repository] = JSON.parse(scope);
  const instances = format === "archscope-instances-v1";
  let state: EditState = "loading";
  let revision = 0;
  let edit: Edit | undefined;
  let legacy = false;
  let queued: Edit | undefined;
  async function load() {
    try {
      valid(
        (instances || format === "archscope-layout-v1") &&
          typeof view_key === "string" &&
          view_key,
      );
      valid(
        Number.isInteger(mode) &&
          mode >= 0 &&
          mode <= 10 &&
          typeof repository === "string",
      );
      const query = new URLSearchParams({
        mode: String(mode),
        repository,
        instances: String(instances),
      });
      const result = object(await request("edits?" + query, "GET"));
      valid(result.version === 1 && result.view_key === view_key);
      valid(
        typeof result.revision === "number" &&
          Number.isSafeInteger(result.revision) &&
          result.revision >= 0,
      );
      revision = result.revision as number;
      if (revision === 0) {
        valid(result.edit === null);
        try {
          edit = browser();
        } catch {
          state = "legacy_failed";
          return;
        }
        legacy = !!edit;
      } else edit = parseEdit(object(result.edit));
      state = "ready";
    } catch {
      state = "load_failed";
    }
  }
  async function save(next: Edit) {
    if (state !== "ready" && state !== "saving") return;
    edit = queued = next;
    if (state === "saving") return;
    state = "saving";
    changed();
    try {
      while (queued) {
        const value = parseEdit(queued);
        queued = undefined;
        const result = object(
          await request("edits", "PUT", {
            version: 1,
            view_key,
            mode,
            repository,
            instances,
            revision,
            edit: value,
          }),
        );
        valid(result.revision === revision + 1);
        revision++;
        legacy = false;
      }
      state = "ready";
    } catch {
      state = "write_failed";
    }
    changed();
  }
  return {
    loaded: load(),
    save,
    skipLegacy() {
      // Only a confirmed empty server view may ignore a damaged local copy.
      if (state === "legacy_failed") {
        state = "ready";
        changed();
      }
    },
    get edit() {
      return edit;
    },
    get legacy() {
      return legacy;
    },
    get state() {
      return state;
    },
  };
}
