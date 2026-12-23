import type { Edit } from "./edit";
function valid(value: unknown): asserts value {
  if (!value) throw Error("形式が正しくありません");
}
function object(v: unknown) {
  valid(v && typeof v === "object" && !Array.isArray(v));
  return v as Record<string, unknown>;
}
function text(v: unknown, max = 1024) {
  valid(
    typeof v === "string" &&
      v.length &&
      v.length <= max &&
      !["__proto__", "prototype", "constructor"].includes(v),
  );
  return v as string;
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
      return [text(id), { x: x as number, y: y as number }];
    }),
  );
}
export function restore(raw: string): Edit {
  valid(raw.length <= 2000000);
  const envelope = object(JSON.parse(raw));
  valid(envelope.format === "archscope-edits" && envelope.version === 1);
  const d = object(envelope.edit);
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
    hidden: list(d.hidden).map((v) => text(v)),
    muted: list(d.muted).map((v) => text(v, 8192)),
    added: list(d.added).map((v) => {
      const { a, b, label } = object(v);
      valid(a !== b && label === "手動");
      return { a: text(a), b: text(b), label: "手動" };
    }),
    groups: list(d.groups ?? []).map((v) => {
      const { id, name, members, closed } = object(v);
      valid(/^group-[a-f0-9-]+$/.test(text(id)) && typeof closed === "boolean");
      return {
        id: text(id),
        name: text(name, 40),
        members: list(members).map((m) => text(m)),
        closed: closed as boolean,
      };
    }),
  };
}
export function serialize(edit: Edit) {
  return JSON.stringify({ format: "archscope-edits", version: 1, edit });
}
