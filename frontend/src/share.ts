import policy from "../../src/archscope/share_policy.json" with { type: "json" };
import type { Layout } from "./layout";
import type { Graph, Link } from "./model";

/** Export from a minimal allowlisted projection, never from an inventory snapshot. */
export type Level = "local" | "team" | "external" | "public";
type Node = Pick<
  Graph["nodes"][string],
  "id" | "logical_id" | "type" | "annotation" | "manualOrigin"
>;
export function dashPattern({
  conditional,
  inferred,
}: Pick<Link, "conditional" | "inferred">) {
  if (conditional) return inferred ? "6 4 2 4" : "2 4";
  return inferred ? "6 5" : undefined;
}
const services = new Set(
  policy.categories.filter(
    (c) => !["AWS", "CI", "Manual", "External"].includes(c),
  ),
);
const relations = new Set(policy.relations);
const { minimumDigits, visibleSuffix } = policy.accountMask;
const accountDigits = new RegExp(`[0-9]{${minimumDigits},}`, "g");
const hiddenDigits = "*".repeat(minimumDigits - visibleSuffix);
const mask = (s: string) =>
  s.replace(
    accountDigits,
    (x) => hiddenDigits + x.slice(x.length - visibleSuffix),
  );
export function project(nodes: Node[], links: Link[], level: Level) {
  const ids = new Map(nodes.map((n, i) => [n.id, "n" + (i + 1)]));
  const vertices = nodes.map((n, i) => {
    const [provider, service] = n.type.split("::");
    const origin = n.manualOrigin ?? provider;
    const manual = origin === "External" || origin === "Manual";
    const category = manual
      ? origin
      : services.has(service)
        ? service
        : provider === "CI"
          ? "CI"
          : "AWS";
    const local = level === "local",
      team = level === "team";
    const name = local
      ? n.annotation?.label || n.logical_id
      : team
        ? manual
          ? category + "-" + (i + 1)
          : mask(n.logical_id)
        : level === "external"
          ? category + "-" + (i + 1)
          : category;
    return {
      id: "n" + (i + 1),
      name,
      type: local ? n.type : team ? mask(n.type) : category,
    };
  });
  const edges = links.map((l) => {
    const from = ids.get(l.a),
      to = ids.get(l.b);
    if (!from || !to) throw Error("接続先が見つかりません");
    const label =
      level === "public"
        ? "接続"
        : relations.has(l.label.replace(/ \?$/, ""))
          ? l.label
          : level === "local"
            ? l.label
            : "関連";
    return {
      from,
      to,
      label,
      conditional: !!l.conditional,
      inferred: !!l.inferred,
    };
  });
  return { nodes: vertices, edges };
}
export type Projection = ReturnType<typeof project>;
type Point = { x: number; y: number };
type Box = Point & { w: number; h: number };
type Options = Partial<Pick<Layout, "frames" | "paths">> & { local?: boolean };
const escape = (s: string) =>
  s
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replace(/[\u0000-\u001f\ufffe\uffff]/g, " ");
const frameTypes = new Set([
  "Account",
  "Region",
  "VPC",
  "Stack",
  "Subnet",
  "Subnets",
  "Public",
  "Private",
  "AZ",
  "Group",
  "Layer",
  "Repository",
  "File",
]);
const root = { x: -30, y: -30, id: "1", w: Infinity, h: Infinity, parent: "" };
function valid(p: Point) {
  if (!p || !Number.isFinite(p.x) || !Number.isFinite(p.y))
    throw Error("配置を確認できません");
}
function inside(box: Box, child: Box) {
  return (
    child.x >= box.x &&
    child.y >= box.y &&
    child.x + child.w <= box.x + box.w &&
    child.y + child.h <= box.y + box.h
  );
}
function geometry(r: Box, parent: Point) {
  return (
    '<mxGeometry x="' +
    (r.x - parent.x) +
    '" y="' +
    (r.y - parent.y) +
    '" width="' +
    r.w +
    '" height="' +
    r.h +
    '" as="geometry"/>'
  );
}

// Keep graph cell IDs synthetic: original graph and frame IDs may contain
// file paths, resource names or manual group labels.
export function drawio(
  data: Projection,
  locations: Point[],
  options: Options = {},
) {
  const cells: string[] = [];
  const containers = new Map<string, typeof root>([[root.id, root]]);
  const frames = [...(options.frames ?? [])].sort(
    (a, b) => b.w * b.h - a.w * a.h,
  );
  const owner = (box: Box) => {
    let parent = root;
    for (const f of containers.values())
      if (f !== root && inside(f, box) && f.w * f.h < parent.w * parent.h)
        parent = f;
    return parent;
  };
  frames.forEach((f, i) => {
    valid(f);
    if (!Number.isFinite(f.w) || !Number.isFinite(f.h) || f.w <= 0 || f.h <= 0)
      throw Error("枠の配置を確認できません");
    const parent = owner(f);
    const id = "g" + (i + 1);
    containers.set(id, { ...f, id, parent: parent.id });
    const kind = frameTypes.has(f.kind) ? f.kind : "Group";
    const label = options.local && f.label ? kind + " ・ " + f.label : kind;
    cells.push(
      '<mxCell id="' +
        id +
        '" value="' +
        escape(label) +
        '" vertex="1" parent="' +
        parent.id +
        '" connectable="0" style="container=1;recursiveResize=0;collapsible=0;html=0;rounded=1;verticalAlign=top;align=left;spacingTop=5;spacingLeft=9;fontStyle=1;fontColor=#375B75;fillColor=#F5F9FC;fillOpacity=55;strokeColor=#7894B0;dashed=1;">' +
        geometry(f, parent) +
        "</mxCell>",
    );
  });
  const parentOf = new Map<string, typeof root>();
  if (
    data.nodes.length !== locations.length ||
    (options.paths && options.paths.length !== data.edges.length)
  )
    throw Error("図と配置の件数が一致しません");
  data.nodes.forEach((n, i) => {
    if (!/^n[1-9]\d*$/.test(n.id) || parentOf.has(n.id))
      throw Error("図の識別子を確認できません");
    valid(locations[i]);
    const box = { ...locations[i], w: 200, h: 86 };
    const parent = owner(box);
    parentOf.set(n.id, parent);
    cells.push(
      '<mxCell id="' +
        n.id +
        '" value="' +
        escape(n.name) +
        "&#10;" +
        escape(n.type) +
        '" vertex="1" parent="' +
        parent.id +
        '" style="rounded=1;whiteSpace=wrap;html=0;fillColor=#F3F7FB;strokeColor=#5D819C;fontColor=#17304B;spacing=6;">' +
        geometry(box, parent) +
        "</mxCell>",
    );
  });
  // Bend points and cell coordinates are relative to their enclosing container.
  data.edges.forEach((line, i) => {
    const a = parentOf.get(line.from),
      b = parentOf.get(line.to);
    if (!a || !b) throw Error("接続先が見つかりません");
    const ancestors = new Set<string>();
    for (
      let part: typeof root | undefined = a;
      part;
      part = containers.get(part.parent)
    )
      ancestors.add(part.id);
    let parent = b;
    while (!ancestors.has(parent.id)) parent = containers.get(parent.parent)!;
    const path = options.paths?.[i];
    path?.forEach(valid);
    const bends = path
      ?.slice(1, -1)
      .map(
        (p) =>
          '<mxPoint x="' +
          (p.x - parent.x) +
          '" y="' +
          (p.y - parent.y) +
          '"/>',
      )
      .join("");
    const dash = dashPattern(line);
    const stroke = dash ? "dashed=1;dashPattern=" + dash : "dashed=0";
    const route = bends ? "noEdgeStyle=1" : "edgeStyle=orthogonalEdgeStyle";
    const color = line.inferred
      ? "#8254B5"
      : line.conditional
        ? "#A0660A"
        : "#466C8B";
    cells.push(
      '<mxCell id="e' +
        i +
        '" value="' +
        escape(line.label) +
        '" source="' +
        line.from +
        '" target="' +
        line.to +
        '" edge="1" parent="' +
        parent.id +
        '" style="' +
        route +
        ";endArrow=block;endFill=1;html=0;strokeColor=" +
        color +
        ";labelBackgroundColor=#FFFFFF;" +
        stroke +
        '"><mxGeometry relative="1" as="geometry">' +
        (bends ? '<Array as="points">' + bends + "</Array>" : "") +
        "</mxGeometry></mxCell>",
    );
  });
  return (
    '<mxfile><diagram name="ArchScope"><mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>' +
    cells.join("") +
    "</root></mxGraphModel></diagram></mxfile>"
  );
}

export function shortLabel(value: string) {
  const chars = Array.from(value.replace(/^aws_[\w-]+\./, ""));
  const size = chars.some((c) => c.codePointAt(0)! > 255) ? 11 : 18;
  const head = Math.ceil(size / 2);
  return chars.length <= size
    ? chars.join("")
    : chars.slice(0, head).join("") +
        "…" +
        chars.slice(-(size - head - 1)).join("");
}
