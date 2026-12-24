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
const services = new Set([
  "EC2",
  "ElasticLoadBalancingV2",
  "AutoScaling",
  "RDS",
  "DocDB",
  "Cognito",
  "ECR",
  "ElastiCache",
  "DynamoDB",
  "Lambda",
  "S3",
  "IAM",
  "CloudFront",
  "ECS",
  "EKS",
  "SNS",
  "SQS",
  "Route53",
  "ApiGateway",
  "ApiGatewayV2",
  "Events",
  "StepFunctions",
  "OpenSearchService",
  "OpenSearchServerless",
  "WAFv2",
  "Scheduler",
  "SSM",
  "Logs",
  "CloudWatch",
  "KMS",
  "EFS",
  "CloudFormation",
]);
const relations = new Set([
  "包含",
  "関連",
  "依存",
  "PutItem",
  "GetItem",
  "PutObject",
  "GetObject",
  "SendMessage",
  "TRAFFIC",
  "DNS",
  "EVENT",
  "DATA_ACCESS",
]);
const mask = (s: string) =>
  s.replace(/\d{12}/g, (x) => "********" + x.slice(-4));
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
const escape = (s: string) =>
  s
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replace(/[\u0000-\u001f]/g, " ");
export function drawio(
  data: Projection,
  locations: { x: number; y: number }[],
) {
  const cells = data.nodes.map((n, i) => {
    const p = locations[i];
    if (!p || !Number.isFinite(p.x + p.y)) throw Error("配置を確認できません");
    return `<mxCell id="${n.id}" value="${escape(n.name)}&#10;${escape(n.type)}" vertex="1" parent="1" style="rounded=1;whiteSpace=wrap;html=0;fillColor=#F3F7FB;strokeColor=#5D819C;"><mxGeometry x="${p.x + 30}" y="${p.y + 30}" width="180" height="82" as="geometry"/></mxCell>`;
  });
  data.edges.forEach((l, i) => {
    const pattern = dashPattern(l);
    const stroke = pattern ? "dashed=1;dashPattern=" + pattern : "dashed=0";
    cells.push(
      `<mxCell id="e${i}" value="${escape(l.label)}" source="${l.from}" target="${l.to}" edge="1" parent="1" style="edgeStyle=orthogonalEdgeStyle;endArrow=block;html=0;${stroke}"><mxGeometry relative="1" as="geometry"/></mxCell>`,
    );
  });
  return `<mxfile><diagram name="ArchScope"><mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>${cells.join("")}</root></mxGraphModel></diagram></mxfile>`;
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
