import type { Graph, Link } from "./model";
import type { Edit } from "./editModel";
import type { ResourceFilter } from "./resourceFilter";
import type { Projection } from "./share";

export type View = {
  mode: number;
  expandTF?: boolean;
  depth?: number;
  dep: boolean;
  inactive: boolean;
  stacks: boolean;
  stack: string;
  repository: string;
  narrow: string;
  hide?: ResourceFilter;
  resourceTypes?: string[];
  excludedServices?: string[];
  resourceIds?: string[];
  nearby: boolean;
  inferred: boolean;
  targetIndex: number;
  sel: string;
  edit: Edit;
  camera?: { zoom: number; fit?: number; x: number; y: number };
};
export type Snapshot = {
  dark: boolean;
  graph: Graph;
  view?: View;
  sharedLinks?: Link[];
};

type Comparison = NonNullable<Graph["comparison"]>[number];
function changes(fields: Comparison["changes"]) {
  return Object.fromEntries(
    Object.keys(fields || {}).map((field) => [
      field,
      { design: "非収録", actual: "非収録" },
    ]),
  );
}
function statuses(rows?: Graph["comparison"]) {
  return rows?.map(({ node, status, changes: fields, instances }) => ({
    node,
    status,
    changes: changes(fields),
    instances: instances?.map((i) => ({
      status: i.status,
      tf_instance_id: i.tf_instance_id,
      changes: changes(i.changes),
    })),
  }));
}

const startupOperations = new Set([
  "EFS",
  "S3",
  "RDS",
  "cfn-init",
  "SSM",
  "SecretsManager",
]);

// Copy display fields explicitly. Do not serialize the input graph, settings or inventory.
export function localGraph(g: Graph): Graph {
  const groups = new Map<string, string>();
  for (const row of g.inferred ?? []) {
    if (row.conflict && !groups.has(row.conflict))
      groups.set(row.conflict, "group-" + groups.size);
  }
  const nodes = Object.fromEntries(
    Object.values(g.nodes).map((n) => {
      const expected = Object.fromEntries(
        Object.entries(n.expected || {}).filter(([k]) =>
          [
            "AvailabilityZone",
            "DestinationCidrBlock",
            "Protocol",
            "Port",
          ].includes(k),
        ),
      );
      if (
        n.type === "AWS::ElasticLoadBalancingV2::LoadBalancer" &&
        ["application", "network", "gateway"].includes(n.expected?.Type || "")
      )
        expected.Type = n.expected!.Type;
      return [
        n.id,
        {
          id: n.id,
          logical_id: n.logical_id,
          type: n.type,
          repository: n.repository,
          stack_id: n.stack_id,
          state: n.state,
          instance_count: n.instance_count,
          tf_instances: n.tf_instances?.map(({ id, index }) => ({ id, index })),
          framework: n.framework,
          schedule_state: n.schedule_state,
          schedule_expression: n.schedule_expression,
          bootstrap: n.bootstrap && {
            operations: n.bootstrap.operations.filter((op) =>
              startupOperations.has(op),
            ),
            line: Number.isSafeInteger(n.bootstrap.line)
              ? n.bootstrap.line
              : undefined,
          },
          expected,
          source: { template: n.source?.template || "", line: n.source?.line },
          annotation: n.annotation?.label
            ? { label: n.annotation.label, note: "" }
            : undefined,
        },
      ];
    }),
  );
  const references = Object.fromEntries(
    Object.entries(g.references || {}).map(([key, r]) => [
      key,
      {
        source_entity: r.source_entity,
        status: r.status,
        path: r.path,
        resolved_target_ids: r.resolved_target_ids,
        source: r.source && {
          template: r.source.template,
          line: r.source.line,
        },
      },
    ]),
  );
  return {
    nodes,
    metadata:
      g.metadata?.repository_roles || g.metadata?.partial
        ? {
            ...(g.metadata.repository_roles && {
              repository_roles: g.metadata.repository_roles,
            }),
            ...(g.metadata.partial && { partial: true }),
          }
        : undefined,
    references,
    cfn:
      g.cfn &&
      Object.fromEntries(
        Object.keys(g.cfn).map((key) => [key, { file: "", fields: {} }]),
      ),
    edges: g.edges.map(
      ({
        source_id,
        target_id,
        kind,
        status,
        operation,
        rule_id,
        reference,
        tf_pairs,
        evidence_sites,
      }) => ({
        evidence_sites: evidence_sites?.map(({ node, template, line }) => ({
          node,
          template,
          line,
        })),
        tf_pairs: tf_pairs?.map(({ from, to }) => ({ from, to })),
        source_id,
        target_id,
        kind,
        status,
        operation,
        rule_id,
        reference,
      }),
    ),
    code_operations: g.code_operations.map(
      ({ from, to, operation, source }) => ({
        from,
        to,
        operation,
        source: { file: source.file, operation_line: source.operation_line },
      }),
    ),
    diagnostics: g.diagnostics.map(({ code }) => ({ code })),
    comparison: statuses(g.comparison),
    targets: g.targets?.map((t, i) => ({
      account: "対象 " + (i + 1),
      region: t.region,
      error: t.error ? "未取得" : undefined,
      comparison: statuses(t.comparison),
    })),
    inferred: g.inferred?.map(
      ({
        from,
        to,
        operation,
        file,
        line,
        decision,
        review_edge,
        confidence,
        evidence_sites,
        conflict,
        conflict_resolved,
      }) => ({
        from,
        to,
        operation,
        file,
        line,
        decision,
        review_edge: review_edge ? "review" : undefined,
        confidence,
        evidence_sites: evidence_sites?.map(({ file, line }) => ({
          file,
          line,
        })),
        conflict: conflict ? groups.get(conflict) : undefined,
        conflict_resolved,
      }),
    ),
  };
}

// Shared files contain exactly the redacted vertices and connections from the preview.
export function sharedSnapshot(
  projection: Projection,
  dark: boolean,
  partial = false,
): Snapshot {
  const nodes = Object.fromEntries(
    projection.nodes.map(({ id, name, type }) => [
      id,
      { id, logical_id: name, type, source: { template: "共有用" } },
    ]),
  );
  return {
    dark,
    graph: {
      nodes,
      edges: [],
      code_operations: [],
      diagnostics: [],
      ...(partial && { metadata: { partial: true } }),
    },
    sharedLinks: projection.edges.map(
      ({ from, to, label, conditional, inferred }) => ({
        a: from,
        b: to,
        label,
        conditional,
        inferred,
      }),
    ),
  };
}

export function renderHtml(snapshot: Snapshot, script: string, css: string) {
  if (
    !script.trim() ||
    !css.trim() ||
    /<\/script/i.test(script) ||
    /<\/style/i.test(css)
  )
    throw Error("表示用ファイルを確認できません");
  const data = JSON.stringify(snapshot).replaceAll("<", "\\u003c");
  return `<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ArchScope 構成図</title><style>${css}</style></head>
<body><div id="root"></div><noscript>構成図の表示には JavaScript を有効にしてください。</noscript>
<script type="application/json" id="archscope-snapshot">${data}</script>
<script id="archscope-viewer">${script}</script></body></html>`;
}

export async function downloadHtml(snapshot: Snapshot, signal?: AbortSignal) {
  const viewer = document.getElementById("archscope-viewer");
  const [script, css] = viewer
    ? [
        viewer.textContent || "",
        document.querySelector("style")?.textContent || "",
      ]
    : await Promise.all(
        ["/app.js", "/app.css"].map(async (path) => {
          const r = await fetch(path, {
            signal,
            mode: "same-origin",
            redirect: "error",
          });
          if (!r.ok) throw Error("HTMLの表示用ファイルを取得できません");
          return r.text();
        }),
      );
  if (signal?.aborted) return;
  const url = URL.createObjectURL(
    new Blob([renderHtml(snapshot, script, css)], {
      type: "text/html;charset=utf-8",
    }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = "archscope.html";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
