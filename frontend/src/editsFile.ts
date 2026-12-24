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
  const raw = storage.getItem(scope);
  return {
    scope,
    data: raw === null ? undefined : restoreStored(raw),
    save: (value: Edit) =>
      storage.setItem(scope, JSON.stringify(parseEdit(value))),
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
