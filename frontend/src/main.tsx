import { physicalView, componentLabel, settingsFor } from "./physical";
import { shortLabel, project, type Level } from "./share";
import {
  downloadHtml,
  localGraph,
  sharedSnapshot,
  type Snapshot,
} from "./standalone";
import { captureCamera } from "./ZoomCanvas";
import { downloadFigure } from "./export";
import { ZoomCanvas } from "./ZoomCanvas";
import { useState, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { arrange, groups, Frames, icon, color, type Layout } from "./layout";
import "./style.css";
import { Settings, request as api, type Options } from "./settings";
import "./settings.css";
import {
  ResourceTools,
  ResourceTags,
  ResourceTable,
  ListIcon,
  ResourceIcon,
} from "./ResourceList";
import { defaultResourceSort, sortResources } from "./resourceSort";
import { filterResources, noFilter, selectionMatcher } from "./resourceFilter";
import { visible, names, overview } from "./views";
import { position, useEdits } from "./edit";
import { Parameters, type Inputs, type Schema } from "./cloudformation";
import { Projects } from "./projects";
type Job = {
  job: string;
  status: string;
  stage?: string;
  message?: string;
  file_hits?: number;
  analysed: number;
  reused: number;
  resumable: boolean;
};

type Run = { id: number; stamp: string; count: number; partial: number };
type History = {
  view_key?: string;
  environment?: string;
  repo: string;
  config: string | null;
  runs: Run[];
};
type Annotation = { label: string; note: string };
type NodeData = {
  instance_count?: number;
  stack_id?: string;
  bootstrap?: { operations: string[]; line?: number };
  manualGroup?: string;
  repository?: string;
  annotation?: Annotation;
  id: string;
  logical_id: string;
  type: string;
  source: { template: string; line?: number };
  state?: string;
  expected?: Record<string, string>;
};
export type Link = {
  a: string;
  b: string;
  label: string;
  evidence?: string;
  conditional?: boolean;
  inferred?: boolean;
  src?: string;
};
export type Graph = {
  cfn?: Schema;
  nested_templates?: Record<string, string>;
  stackGroups?: boolean;
  references?: Record<
    string,
    {
      source?: { template: string; line?: number };
      source_entity: string;
      path: string;
      status: string;
      resolved_target_ids: string[];
    }
  >;
  targets?: {
    account: string;
    region: string;
    inventory?: Graph["inventory"];
    comparison?: Graph["comparison"];
    error?: string;
  }[];
  inventory?: {
    account: string;
    region: string;
    cached?: boolean;
    calls: number;
    unmanaged_candidates?: { type: string; id: string }[];
    items: { id: string; type: string; properties: Record<string, unknown> }[];
  };
  investigation?: {
    reason: string;
    intent: string[];
    history: {
      round: number;
      node: string;
      action: string;
      result: Record<string, unknown>;
    }[];
  };
  operation_summary?: Record<string, number>;
  ai_usage?: {
    provider?: string;
    model?: string;
    api_attempts: number;
    cache_hit?: boolean;
    estimated_usd?: string;
    input_tokens?: number;
    output_tokens?: number;
    mode: string;
  };
  inferred?: {
    review_edge?: string;
    decision?: "approved" | "rejected" | "pending";
    from: string;
    to: string;
    operation: string;
    file: string;
    line: number;
  }[];
  comparison?: {
    via?: string;
    candidates?: string[];
    instances?: {
      id?: string;
      status: string;
      changes: Record<string, { design: string; actual: string }>;
    }[];
    id?: string;
    node: string;
    status: string;
    changes: Record<string, { design: string; actual: string }>;
  }[];
  nodes: Record<string, NodeData>;
  edges: {
    operation?: string;
    rule_id?: string;
    via?: string[];
    reference?: string;
    source_id: string;
    target_id: string;
    kind: string;
    status: string;
  }[];
  code_operations: {
    from: string;
    to: string;
    operation: string;
    source: { file: string; operation_line: number };
  }[];
  diagnostics: { code: string; scope?: string }[];
};
type Change = {
  key: string[];
  status: string;
  before: string | null;
  after: string | null;
};
const short = (s: string) => s.split("#").pop()!;
const stamp = (r: Run) => new Date(r.stamp).toLocaleString("ja-JP");
function transport(g: Graph, e: Graph["edges"][number]) {
  if (e.kind !== "TRAFFIC") return "";
  for (const id of [e.target_id, e.source_id]) {
    const p = g.nodes[id]?.expected;
    if (
      p?.Protocol &&
      /^(HTTPS?|TCP|UDP|TLS|TCP_UDP|GENEVE)$/i.test(p.Protocol)
    )
      return p.Protocol + (p.Port ? " / " + p.Port : "");
  }
  return "";
}
import { bundleRoutes } from "./bundles";
import { combine, positioner } from "./relations";
function links(g: Graph, dep: boolean): Link[] {
  return [
    ...combine(
      g.edges
        .filter(
          (e) =>
            e.status !== "inactive" &&
            (dep ||
              (e.kind !== "DEPENDENCY" &&
                !(
                  e.kind === "CONTAINS" &&
                  g.nodes[e.source_id]?.type === "AWS::EC2::VPC"
                ))),
        )
        .map((e) => ({
          evidence: e.via
            ? e.via.join(" → ") + " 経由"
            : e.reference && g.references?.[e.reference]?.source
              ? g.references[e.reference].source?.template +
                ":" +
                (g.references[e.reference].source?.line || "?")
              : undefined,
          a: e.source_id,
          b: e.target_id,
          label:
            (e.status === "conditional" ? "条件付き " : "") +
            (e.via
              ? "転送"
              : transport(g, e) ||
                (
                  {
                    CONTAINS: "包含",
                    ASSOCIATION: "関連",
                    DEPENDENCY: "依存",
                    BOOTSTRAP: "起動時 " + (e.operation || ""),
                    CONFIG_REFERENCE: "設定参照 " + (e.operation || ""),
                    SERVICE_DNS: "サービスDNS",
                    SELECTOR: "ラベル一致",
                    DECLARES: "コマンド定義",
                    NEEDS: "先行ジョブ",
                    ROLE: "ロール",
                    CHART: "チャート依存",
                  } as Record<string, string>
                )[e.kind] ||
                e.kind),
          conditional: e.status === "conditional",
        })),
      !!g.cfn,
    ),
    ...(g.inferred || [])
      .filter((o) => o.decision !== "rejected" && !o.review_edge)
      .map((o) => ({
        a: o.from,
        b: o.to,
        label: o.operation + " ?",
        src:
          (o.decision === "approved" ? "承認済みの推定 " : "推定 ") +
          o.file +
          ":" +
          o.line,
        inferred: true,
      })),
    ...g.code_operations.map((o) => ({
      a: o.from,
      b: o.to,
      label: o.operation,
      src: o.source.file + ":" + o.source.operation_line,
    })),
  ].filter((e) => g.nodes[e.a] && g.nodes[e.b]);
}
import { applicationGrid, detail, levels, layered, tiers } from "./levels";
function SystemIcon({ type }: { type: string }) {
  const database = type === "CI::Endpoint::DB";
  const workload = type.startsWith("CI::Kubernetes::");
  return (
    <g
      transform="translate(78 1)"
      fill="none"
      stroke="white"
      strokeWidth="1.8"
      strokeLinejoin="round"
    >
      <rect
        width="44"
        height="44"
        rx="8"
        stroke="none"
        fill={workload ? "#3569b8" : database ? "#326b80" : "#465974"}
      />
      {database ? (
        <>
          <ellipse cx="22" cy="13" rx="11" ry="4" />
          <path d="M11 13v18a11 4 0 0 0 22 0V13M11 22a11 4 0 0 0 22 0" />
        </>
      ) : workload ? (
        <path d="M22 8 34 15v14L22 36 10 29V15ZM10 15l12 7 12-7M22 22v14" />
      ) : (
        <>
          <circle cx="22" cy="22" r="13" />
          <ellipse cx="22" cy="22" rx="6" ry="13" />
          <path d="M9 22h26M11 15h22M11 29h22" />
        </>
      )}
    </g>
  );
}

const sourceColor = "#39769e",
  targetColor = "#9253a0";
function DependencyBadge({
  source,
  target,
}: {
  source: boolean;
  target: boolean;
}) {
  function badge(x: number, name: string, tone: string, fill: string) {
    return (
      <g transform={`translate(${x} -10)`}>
        <rect width="56" height="20" rx="6" fill={fill} stroke={tone} />
        <text
          x="28"
          y="14"
          fontSize="12"
          fontWeight="600"
          textAnchor="middle"
          fill={tone}
        >
          {name}
        </text>
      </g>
    );
  }
  return (
    <g pointerEvents="none">
      {target && (
        <rect
          x="-4"
          y="-4"
          width="208"
          height="94"
          rx="10"
          stroke={targetColor}
          strokeWidth="1.5"
          style={{ fill: "none" }}
        />
      )}
      {source && badge(136, "依存元", sourceColor, "#eef7fc")}
      {target && badge(source ? 8 : 136, "依存先", targetColor, "#fcf2ff")}
    </g>
  );
}

function Diagram({
  placement,
  depth,
  graph,
  select,
  selected,
  editor,
  lines,
}: {
  graph: Graph;
  placement?: Graph;
  depth: number;
  select: (v: string) => void;
  selected: string;
  editor: ReturnType<typeof useEdits>;
  lines: Link[];
}) {
  const [base, set] = useState<Layout>();
  const [drag, dragging] = useState<{
    id: string;
    x: number;
    y: number;
    origin: { x: number; y: number };
    preview?: { x: number; y: number };
  }>();
  const layout = position(
    base,
    lines,
    drag?.preview ? { ...editor.pins, [drag.id]: drag.preview } : editor.pins,
  );
  function dragPoint(e: React.PointerEvent<SVGGElement>, id: string) {
    if (
      !drag ||
      drag.id !== id ||
      !e.currentTarget.hasPointerCapture(e.pointerId)
    )
      return;
    const m = e.currentTarget.ownerSVGElement?.getScreenCTM();
    if (!m || Math.hypot(e.clientX - drag.x, e.clientY - drag.y) <= 4) return;
    return {
      x: drag.origin.x + (e.clientX - drag.x) / m.a,
      y: drag.origin.y + (e.clientY - drag.y) / m.d,
    };
  }

  const [failed, fail] = useState(false);
  const indices = new Map(Object.keys(graph.nodes).map((id, i) => [id, i]));
  const signature = JSON.stringify([
    groups(graph, placement),
    lines,
    depth <= 2 ? tiers(graph.nodes) : null,
    Object.fromEntries(
      Object.values(graph.nodes).map((n) => [
        n.id,
        n.manualGroup ? "" : n.type,
      ]),
    ),
    !!placement,
  ]);
  useEffect(() => {
    let alive = true;
    set(undefined);
    fail(false);
    const [ids, connections, columns, types, physical] = JSON.parse(signature);
    Promise.resolve(
      applicationGrid(types, connections) ||
        (columns && layered(columns, connections)) ||
        arrange(ids, connections, physical),
    )
      .then((g) => {
        if (alive) set(g);
      })
      .catch(() => {
        if (alive) fail(true);
      });
    return () => {
      alive = false;
    };
  }, [signature]);
  if (!layout)
    return (
      <p>
        {failed
          ? "配置できません。リソース一覧を確認してください。"
          : "配置を計算中…"}
      </p>
    );
  const { branches, sources, targets, outlines } = bundleRoutes(
    layout,
    lines,
    selected,
  );
  const place = positioner(
    Object.values(layout.pos),
    layout.w - 20,
    layout.h - 20,
  );
  return (
    <ZoomCanvas camera={initial?.camera}>
      <svg viewBox={`-20 -20 ${layout.w} ${layout.h}`}>
        <defs>
          <marker
            id="arr"
            markerWidth="7"
            markerHeight="7"
            refX="6"
            refY="3"
            orient="auto"
          >
            <path d="M0 0L6 3L0 6Z" fill="#66869b" />
          </marker>
        </defs>
        <Frames frames={layout.frames} physical={!!placement} />
        {outlines.map((box, i) => (
          <rect
            key={i}
            data-sources=""
            x={box.x}
            y={box.y}
            width={box.w}
            height={box.h}
            rx="11"
            fill="#388baf"
            fillOpacity="0.06"
            stroke="#5586a7"
            strokeWidth="1.5"
            strokeDasharray="5 4"
            pointerEvents="none"
          />
        ))}
        {layout.paths.map((path, i) => {
          const line = lines[i];
          if (!line) return null;
          const caption = placement
            ? line.label
                .replace(/TRAFFIC/g, "通信")
                .replace(/DATA_ACCESS/g, "データアクセス")
                .replace(/EVENT/g, "イベント")
            : line.label;
          const compact =
            placement && /^(転送|通信|データアクセス|イベント)$/.test(caption);
          const stroke =
            placement && line.label.includes("転送") ? "#1268bd" : color(line);
          const branch = branches.get(i);
          const trunk = branch?.trunk;
          const hide = branch ? !trunk : compact;
          const label = trunk
            ? (compact ? "" : caption + " ") + "×" + trunk.count
            : caption;
          const { x, y } = hide ? path[0] : place(trunk?.arrow ?? path, label);
          const draw = (points: typeof path, arrow: boolean) => (
            <polyline
              fill="none"
              strokeDasharray={
                line.conditional ? "2 4" : line.inferred ? "6 5" : undefined
              }
              stroke={stroke}
              strokeWidth="2"
              points={points.map((p) => p.x + "," + p.y).join(" ")}
              markerEnd={arrow ? "url(#arr)" : undefined}
            />
          );
          return (
            <g key={i} data-edge={i} data-count={trunk?.count}>
              {draw(branch?.path ?? path, !branch)}
              {trunk && draw(trunk.rail, false)}
              {trunk && draw(trunk.arrow, true)}
              {branch && (
                <circle
                  cx={branch.path[1].x}
                  cy={branch.path[1].y}
                  r="3"
                  fill={stroke}
                />
              )}
              <text
                display={hide ? "none" : undefined}
                x={x}
                y={y}
                stroke="white"
                strokeWidth="4"
                paintOrder="stroke"
                textAnchor="middle"
                fontSize="13"
                fill={stroke}
              >
                {label}
              </text>
            </g>
          );
        })}
        {placement && <Frames frames={layout.frames} physical captions />}
        {Object.entries(layout.pos).map(([id, p]) => {
          const n = graph.nodes[id];
          if (!n) return null;
          const service = n.type.split("::")[1] || "AWS";
          const source = sources.has(id),
            target = targets.has(id);
          const border =
            id === selected
              ? "#05897c"
              : target
                ? targetColor
                : source
                  ? sourceColor
                  : undefined;
          const changed = graph.comparison?.some(
            (d) =>
              d.node === id &&
              (d.status === "changed" ||
                d.instances?.some((i) => i.status === "changed")),
          );
          const tone =
            (
              {
                Lambda: "#db7410",
                EC2: "#d97b16",
                S3: "#27876c",
                DynamoDB: "#3465cc",
              } as Record<string, string>
            )[service] || "#7661bb";
          return (
            <g
              key={id}
              opacity={n.state === "false" ? 0.48 : 1}
              data-index={indices.get(id)}
              data-dependency-source={source ? "" : undefined}
              data-dependency-target={target ? "" : undefined}
              role="button"
              aria-label={n.annotation?.label || n.logical_id}
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter") select(id);
              }}
              transform={`translate(${p.x} ${p.y})`}
              onClick={() => select(id)}
              onPointerDown={(e) => {
                if (n.type.startsWith("Summary::")) return;
                if (e.button !== 0) return;
                e.currentTarget.setPointerCapture(e.pointerId);
                dragging({ id, x: e.clientX, y: e.clientY, origin: p });
              }}
              onPointerMove={(e) => {
                if (drag?.id !== id) return;
                const preview = dragPoint(e, id);
                if (preview || drag.preview) dragging({ ...drag, preview });
              }}
              onPointerCancel={() => dragging(undefined)}
              onLostPointerCapture={() => dragging(undefined)}
              onPointerUp={(e) => {
                const dest = dragPoint(e, id);
                dragging(undefined);
                if (dest) editor.pin(id, dest);
              }}
              style={{
                cursor: drag?.id === id ? "grabbing" : "grab",
                touchAction: "none",
                userSelect: "none",
              }}
            >
              <title>{n.annotation?.label || n.logical_id}</title>
              {placement ? (
                <>
                  <rect
                    width="200"
                    height="86"
                    rx="7"
                    stroke={
                      border ??
                      (service === "AutoScaling" ? "#d37324" : "transparent")
                    }
                    strokeDasharray={
                      service === "AutoScaling" ? "5 4" : undefined
                    }
                    strokeWidth={id === selected ? 3 : 1.5}
                    fill={changed ? "#fff0d4" : "transparent"}
                  />
                  {icon(n.type) ? (
                    <image
                      x="78"
                      y="1"
                      width="44"
                      height="44"
                      href={icon(n.type)}
                    />
                  ) : !n.type.startsWith("AWS::") ? (
                    <SystemIcon type={n.type} />
                  ) : (
                    <rect
                      x="80"
                      y="3"
                      width="40"
                      height="40"
                      rx="8"
                      fill={tone}
                    />
                  )}
                  <text
                    x="100"
                    y="81"
                    textAnchor="middle"
                    fontSize="13"
                    fill="#38526b"
                  >
                    {componentLabel(n)}
                  </text>
                  <text
                    x="100"
                    y="63"
                    textAnchor="middle"
                    fontWeight="600"
                    fontSize="15"
                    fill="#192c45"
                  >
                    {shortLabel(n.annotation?.label || n.logical_id)}
                  </text>
                </>
              ) : (
                <>
                  <rect
                    width="200"
                    height="86"
                    rx="5"
                    stroke={border ?? "#c6d3df"}
                    strokeWidth={id === selected ? 3 : border ? 1.75 : 1}
                    fill={changed ? "#fff0d4" : "white"}
                  />
                  {icon(n.type) ? (
                    <image
                      x="10"
                      y="8"
                      width="32"
                      height="32"
                      href={icon(n.type)}
                    />
                  ) : (
                    <rect
                      x="15"
                      y="16"
                      width="11"
                      height="11"
                      rx="3"
                      fill={tone}
                    />
                  )}
                  <text x="49" y="28" fill={tone} fontSize="13">
                    {n.type.split("::").pop()?.slice(0, 19)}
                  </text>
                  <text
                    x="15"
                    y="66"
                    fill="#192c45"
                    fontWeight="600"
                    fontSize="15"
                  >
                    {shortLabel(n.annotation?.label || n.logical_id)}
                  </text>
                </>
              )}
              {(source || target) && (
                <DependencyBadge source={source} target={target} />
              )}
            </g>
          );
        })}
      </svg>
    </ZoomCanvas>
  );
}

const embedded = document.getElementById("archscope-snapshot");
const snapshot: Snapshot | undefined = embedded
  ? JSON.parse(embedded.textContent!)
  : undefined;
const initial = snapshot?.view;
const shared = !!snapshot?.sharedLinks;
function App() {
  const [dark, toggle] = useState(
    () => snapshot?.dark ?? localStorage.getItem("archscope-theme") === "dark",
  );
  useEffect(() => {
    document.body.classList.toggle("night", dark);
    if (!snapshot)
      localStorage.setItem("archscope-theme", dark ? "dark" : "light");
  }, [dark]);
  const [h, setH] = useState<History>({ repo: "", runs: [], config: null });
  const [id, setId] = useState(snapshot ? 1 : 0),
    [base, setBase] = useState(0);
  const [raw, setG] = useState<Graph | undefined>(snapshot?.graph),
    [selection, pick] = useState(initial?.sel ?? ""),
    [listFilter, setListFilter] = useState(noFilter),
    [listSort, setListSort] = useState(defaultResourceSort);
  const [diff, changes] = useState<Change[]>([]),
    [error, alert] = useState(""),
    [busy, setBusy] = useState(false);
  const [tab, view] = useState(0),
    [dep, show] = useState(initial?.dep ?? false);
  async function refresh() {
    const next = await api<History>("runs");
    setH(next);
    setId(next.runs[0]?.id || 0);
    setBase(next.runs[1]?.id || 0);
  }
  useEffect(() => {
    if (snapshot) return;
    refresh().catch((e) => alert(e.message));
    api<Job>("jobs")
      .then((j) => {
        if (j.status === "running") void run(undefined, undefined, j.job);
        else if (j.job) setJob(j);
      })
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (!id || snapshot) return;
    let alive = true;
    setG(undefined);
    alert("");
    api<Graph>("runs/" + id)
      .then((data) => {
        if (alive) {
          setG(data);
          setListFilter(noFilter);
          pickStack("");
          if (
            Object.keys(data.nested_templates || {}).length ||
            data.edges.some((e) => e.rule_id === "terraform.expression")
          )
            show(true);
          choose(0);
          filterRepo("");
          setDiagramFilter(noFilter);
          pick(
            data.code_operations[0]?.from ||
              Object.values(data.nodes).find((n) => n.state !== "false")?.id ||
              Object.keys(data.nodes)[0] ||
              "",
          );
        }
      })
      .catch((e) => {
        if (alive) alert(e.message);
      });
    return () => {
      alive = false;
    };
  }, [id]);
  useEffect(() => {
    changes([]);
    if (tab !== 2 || !base || !id) return;
    let alive = true;
    alert("");
    api<Change[]>("diff/" + base + "/" + id)
      .then((v) => {
        if (alive) changes(v);
      })
      .catch((e) => {
        if (alive) alert(e.message);
      });
    return () => {
      alive = false;
    };
  }, [tab, base, id]);
  const [projects, manage] = useState(false);
  const [job, setJob] = useState<Job>();
  const [cfn, editCfn] = useState<Inputs>({});
  const [dialog, setDialog] = useState(false);
  const [inactive, showInactive] = useState(initial?.inactive ?? false);
  const [stacks, groupStacks] = useState(initial?.stacks ?? true);
  const [stack, pickStack] = useState(initial?.stack ?? "");
  const [settings, configure] = useState(false);
  async function run(
    opts?: Options,
    resume?: string,
    existing?: string,
    inputs = cfn,
  ) {
    setBusy(true);
    alert("");
    try {
      const id =
        existing ||
        (
          await api<{ job: string }>(
            resume ? "jobs/" + resume + "/resume" : "jobs",
            "POST",
            resume
              ? undefined
              : {
                  ...opts,
                  cfn_inputs: Object.keys(inputs).length ? inputs : undefined,
                },
          )
        ).job;
      while (true) {
        const state = await api<Job>("jobs/" + id);
        setJob(state);
        if (state.status === "failed") throw Error(state.message || "解析失敗");
        if (state.status === "cancelled") return;
        if (state.status === "completed") break;
        await new Promise((resolve) => setTimeout(resolve, 350));
      }
      await refresh();
      view(0);
    } catch (e) {
      if (opts) throw e;
      alert(String(e));
    } finally {
      setBusy(false);
    }
  }
  const [targetIndex, choose] = useState(initial?.targetIndex ?? 0);
  const [repository, filterRepo] = useState(initial?.repository ?? "");
  const current = raw?.targets?.[targetIndex];
  const g =
    current && raw
      ? { ...raw, inventory: current.inventory, comparison: current.comparison }
      : raw;
  const repos = Array.from(
    new Set(
      Object.values(g?.nodes || {})
        .map((n) => n.repository)
        .filter(Boolean),
    ),
  );
  const skippedCodex = g?.diagnostics.find((d) => d.code === "CODEX_SKIPPED");
  const skippedApi = g?.diagnostics.some((d) =>
    ["BEDROCK_SKIPPED", "OPENAI_SKIPPED"].includes(d.code),
  );
  const [mode, changeMode] = useState(initial?.mode ?? 0);
  const [choice, setDepth] = useState<number | undefined>(initial?.depth);
  const depth =
    tab === 0 && !shared && mode <= 1
      ? (choice ??
        (Object.keys(g?.nodes || {}).length > 60 &&
        Object.keys(g?.nodes || {}).length <= 250
          ? 1
          : 4))
      : 4;
  const [inferred, showInferred] = useState(initial?.inferred ?? true);
  const repoNodes = Object.values(g?.nodes || {}).filter(
    (n) =>
      (!repository || n.repository === repository) &&
      (tab !== 0 ||
        !g?.cfn ||
        ((inactive || n.state !== "false") &&
          (!stack || n.stack_id === stack))),
  );
  const source =
    g && (repository || g.cfn)
      ? {
          ...g,
          stackGroups: stacks,
          nodes: Object.fromEntries(repoNodes.map((n) => [n.id, n])),
        }
      : g;
  const editor = useEdits(
    JSON.stringify(["archscope-layout-v1", h.view_key, mode, repository]),
    String(depth),
    snapshot
      ? initial && initial.mode === mode && initial.repository === repository
        ? initial.edit
        : null
      : undefined,
  );
  const [nearby, includeNearby] = useState(initial?.nearby ?? false);
  const [diagramFilter, setDiagramFilter] = useState({
    query: initial?.narrow ?? "",
    types: initial?.resourceTypes ?? [],
    ids: initial?.resourceIds ?? [],
  });
  const matchesSelection = selectionMatcher(diagramFilter);
  const filtering =
    tab === 0 && (!!diagramFilter.query.trim() || !!matchesSelection);
  const hidden = new Set(editor.data.hidden);
  const physical = depth === 3 && mode <= 1;
  const placement =
    physical && !filtering && source
      ? {
          ...source,
          nodes: Object.fromEntries(
            Object.entries(source.nodes).filter(([id]) => !hidden.has(id)),
          ),
        }
      : undefined;
  const viewSource = placement
    ? physicalView(placement, mode === 0 ? "system" : "aws")
    : source;
  const initialView =
    viewSource &&
    visible(
      viewSource,
      snapshot?.sharedLinks ??
        links(viewSource, dep).filter((x) => inferred || !x.inferred),
      tab === 0 ? mode : 0,
      selection,
    );
  const edited =
    initialView && source && tab === 0
      ? editor.apply({ ...source, nodes: initialView.nodes }, initialView.lines)
      : initialView;
  // Offer the same resources before and after the first selection, including
  // settings that Lv.3 normally folds into the physical components.
  const diagramCandidates =
    tab === 0 && source && edited
      ? Object.values(
          placement
            ? editor.apply(
                {
                  ...source,
                  nodes: visible(source, [], mode, selection).nodes,
                },
                [],
              ).nodes
            : edited.nodes,
        )
      : [];
  // The physical projection already chose its components before applying manual edits.
  const reduced =
    edited && tab === 0
      ? placement || filtering
        ? { ...edited, members: {} as Record<string, string[]> }
        : detail(edited, depth)
      : undefined;
  const filtered =
    edited && tab === 0
      ? overview(reduced!, diagramFilter.query, nearby, matchesSelection)
      : edited && {
          ...edited,
          summary: false,
          total: Object.keys(edited.nodes).length,
        };
  const subset =
    source && filtered ? { ...source, nodes: filtered.nodes } : source;
  const nodes = Object.values(subset?.nodes || {});
  const lines = filtered?.lines || [];
  const rows =
    tab === 1
      ? sortResources(filterResources(nodes, listFilter), listSort)
      : nodes;
  const sel =
    tab === 1
      ? ((rows.find((row) => row.id === selection) ?? rows[0])?.id ?? "")
      : selection;
  const n =
    subset?.nodes[sel] ?? (depth === 1 && !filtering ? nodes[0] : undefined);
  const members =
    n &&
    (filtered && "members" in filtered && filtered.members
      ? filtered.members[n.id]
      : reduced?.members[n.id]);
  // The impact view needs its selected resource as the traversal root.
  const collapsibleDetails = !!placement || (filtering && mode !== 10);
  const relatedSettings = n && placement ? settingsFor(placement, n.id) : [];
  const hasBoundaries =
    placement &&
    Object.values(placement.nodes).some(
      (x) => x.state === "true" && /^AWS::EC2::(VPC|Subnet)$/.test(x.type),
    );
  const state = g?.comparison?.find((d) => d.node === sel);
  const status: Record<string, string> = {
    present: "存在確認",
    unknown: "判定不能",
    changed: "設定変更",
    not_found: "指定IDなし",
  };
  function download() {
    const url = URL.createObjectURL(
      new Blob(
        [
          JSON.stringify(
            level === "local" ? raw : projection,
            (key, value) => (key === "annotation" ? undefined : value),
            2,
          ),
        ],
        { type: "application/json" },
      ),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = "architecture-" + id + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const [saving, setSaving] = useState(false);
  async function review(index: number, decision: string) {
    setSaving(true);
    try {
      await api("runs/" + id + "/review/" + index, "PUT", { decision });
      const next = await api<Graph>("runs/" + id);
      setG((prev) => (prev === raw ? next : prev));
    } catch (e) {
      alert(String(e));
    } finally {
      setSaving(false);
    }
  }
  const [level, setLevel] = useState<Level>("local");
  const projection = project(nodes, lines, level);
  const [exporting, exportBusy] = useState(false);
  async function saveHtml() {
    if (!raw || exporting) return;
    exportBusy(true);
    alert("");
    try {
      await downloadHtml(
        level === "local"
          ? {
              dark,
              graph: localGraph(raw),
              view: {
                mode,
                depth: choice,
                dep,
                inactive,
                stacks,
                stack,
                repository,
                narrow: diagramFilter.query,
                resourceTypes: diagramFilter.types,
                resourceIds: diagramFilter.ids,
                nearby,
                inferred,
                targetIndex,
                sel,
                edit: editor.data,
                camera: tab === 0 ? captureCamera() : undefined,
              },
            }
          : sharedSnapshot(projection, dark),
      );
    } catch (e) {
      alert(String(e));
    } finally {
      exportBusy(false);
    }
  }
  const options = h.runs.map((r) => (
    <option key={r.id} value={r.id}>
      #{r.id}　{stamp(r)} {r.partial ? "・部分" : ""}
    </option>
  ));
  return (
    <>
      {projects && <Projects close={() => manage(false)} />}
      {dialog && g?.cfn && (
        <Parameters
          runId={id}
          schema={g.cfn}
          initial={cfn}
          close={() => setDialog(false)}
          apply={(next) => {
            editCfn(next);
            setDialog(false);
            void run(undefined, undefined, undefined, next);
          }}
        />
      )}
      {settings && (
        <Settings
          cfn={cfn}
          busy={busy}
          start={run}
          close={() => configure(false)}
        />
      )}
      {!snapshot && (
        <header>
          <strong>◇ ArchScope</strong>
          <button
            aria-label="ダークモード"
            aria-pressed={dark}
            onClick={() => toggle(!dark)}
          >
            {dark ? "☀ ライト" : "☾ ダーク"}
          </button>
          <span>{h.repo}</span>
          <small>
            {h.environment === "personal" ? "個人環境" : "会社環境"}　 /　
            {h.config || "自動探索"}
          </small>
          <button disabled={busy} onClick={() => manage(true)}>
            プロジェクト
          </button>
          {g?.cfn && (
            <button disabled={busy} onClick={() => setDialog(true)}>
              CFn 解析条件
            </button>
          )}
          <button disabled={busy} onClick={() => configure(true)}>
            AWS・AI 設定
          </button>
          <button disabled={busy} onClick={() => run()}>
            {busy ? "解析中…" : "▷　解析を実行"}
          </button>
        </header>
      )}
      {job && (
        <div className="usage" role="status" data-status={job.status}>
          {job.status === "running"
            ? job.stage
            : job.status === "completed"
              ? "解析完了"
              : job.status === "cancelled"
                ? "中断済み"
                : "解析失敗"}
          　解析 {job.analysed} 件 ・ 再利用 {job.reused} 件{" "}
          {!!job.file_hits &&
            "・式または接続情報を再利用 " + job.file_hits + " ファイル"}
          {job.status === "running" && (
            <button
              onClick={() =>
                api("cancel", "POST").catch((e) => alert(String(e)))
              }
            >
              中断
            </button>
          )}
          {job.status === "cancelled" &&
            (job.resumable ? (
              <button disabled={busy} onClick={() => run(undefined, job.job)}>
                再開
              </button>
            ) : (
              "外部接続を再確認して実行してください"
            ))}
        </div>
      )}
      <nav>
        {[
          "構成図",
          "リソース一覧",
          "履歴比較",
          "診断",
          "AWS 照合",
          "AI 推定",
        ].map((t, i) =>
          snapshot && (i === 2 || (shared && i > 1)) ? null : (
            <button
              key={t}
              onClick={() => {
                view(i);
                alert("");
              }}
              className={i === tab ? "active" : ""}
            >
              {t}
            </button>
          ),
        )}
        {!!id && !snapshot && (
          <select
            aria-label="解析履歴"
            value={id}
            onChange={(e) => setId(+e.target.value)}
          >
            {options}
          </select>
        )}
        {snapshot && (
          <button
            className="offline-theme"
            aria-label="ダークモード"
            aria-pressed={dark}
            onClick={() => toggle(!dark)}
          >
            {dark ? "☀ ライト" : "☾ ダーク"}
          </button>
        )}
        {g && !shared && (
          <details className="download">
            <summary>↓ 出力</summary>
            <section>
              <label>
                出力範囲
                <select
                  aria-label="出力範囲"
                  value={level}
                  onChange={(e) => setLevel(e.target.value as Level)}
                >
                  <option value="local">通常・ローカル用</option>
                  <option value="team">社内共有</option>
                  <option value="external">社外共有</option>
                  <option value="public">公開用</option>
                </select>
              </label>
              <p>
                {level === "local"
                  ? snapshot
                    ? "画面上の変更を別のHTMLファイルとして保存できます。"
                    : "JSONは選択回の全データ（注釈除外）。図は表示名を含みます。"
                  : level === "team"
                    ? "論理名を含みます。12桁の番号は末尾4桁のみ表示。"
                    : "元の名前・定義元・注釈を除外します。"}
              </p>
              {level !== "local" && (
                <details>
                  <summary>共有内容を確認（{nodes.length}件）</summary>
                  <pre>{JSON.stringify(projection, null, 2)}</pre>
                </details>
              )}
              {tab === 0 &&
                (["svg", "png", "drawio"] as const).map((format) => (
                  <button
                    key={format}
                    onClick={() =>
                      downloadFigure(
                        format,
                        id,
                        projection,
                        level === "local",
                      ).catch((e) => alert(String(e)))
                    }
                  >
                    {format.toUpperCase()}
                  </button>
                ))}
              {!snapshot && <button onClick={download}>JSON</button>}
              <button
                className="primary"
                disabled={exporting}
                onClick={saveHtml}
              >
                {exporting ? "作成中…" : "HTML"}
              </button>
              <p>
                {level === "local"
                  ? "HTMLは選択した解析回の全リソース（非表示を含む）・表示名・定義元・図の編集を含みます。オフラインで図の種類とLvを変更できます。"
                  : "HTMLには上の共有プレビューの内容だけを収録します。"}
              </p>
            </section>
          </details>
        )}
      </nav>
      {error && <p role="alert">{error}</p>}
      {!id ? (
        <article>
          <small>ARCHSCOPE　 /　 LOCAL</small>
          <h1>{h.repo} の構成を確認</h1>
          <p>
            CloudFormation・Terraform と Lambda のコードを読み取ります。
            <br />
            AWS や AI への送信はありません。
          </p>
          <button className="primary" onClick={() => run()} disabled={busy}>
            {busy ? "解析中…" : "最初の解析を開始 →"}
          </button>
        </article>
      ) : (
        g && (
          <>
            {g.investigation && (
              <details className="usage">
                <summary>
                  AI調査履歴　{g.investigation.history.length} 操作 ・{" "}
                  {
                    (
                      {
                        complete: "完了",
                        cancelled: "中断",
                        limit: "ラウンド上限",
                        rejected: "対象外または重複",
                        error: "エラー",
                        budget: "予算上限",
                        no_targets: "対象なし",
                        input_limit: "入力上限",
                        api_limit: "AWS API 上限",
                      } as Record<string, string>
                    )[g.investigation.reason]
                  }{" "}
                  ・ {g.investigation.intent.join(" / ")}
                </summary>
                {g.investigation.history.map((h) => (
                  <p key={h.round}>
                    {h.round}　{short(h.node)}　{h.action}　
                    {JSON.stringify(h.result)}
                  </p>
                ))}
              </details>
            )}
            {g.ai_usage && (
              <div
                className="usage"
                role={skippedCodex || skippedApi ? "alert" : "status"}
              >
                {skippedCodex && (
                  <strong>
                    静的解析は完了しました。Codexの結果は反映されていません。
                    {(
                      {
                        MissingCLI:
                          "Codex CLI のインストールを確認してください。",
                        LoginRequired: "ChatGPT のログインを確認してください。",
                        TimeoutError:
                          "タイムアウトしました。設定で制限時間を延ばしてください。",
                        CLIExecutionFailed:
                          "CLI が異常終了しました。モデル設定と接続を確認してください。",
                        InvalidCLIResponse:
                          "CLI の出力を確認できませんでした。",
                        JSONDecodeError: "CLI の応答を読み取れませんでした。",
                      } as Record<string, string>
                    )[skippedCodex.scope || ""] ||
                      "診断を確認してください。"}{" "}
                  </strong>
                )}
                {g.operation_summary && (
                  <span>
                    操作別の推定　
                    {Object.entries(g.operation_summary)
                      .map(([k, v]) => k + " " + v + "件")
                      .join(" ・ ") || "なし"}
                    　
                  </span>
                )}
                {(
                  {
                    codex: "Codex CLI",
                    openai: "OpenAI API",
                    mock: "モック",
                  } as Record<string, string>
                )[g.ai_usage.provider || ""] ||
                  "Bedrock " + (g.ai_usage.mode === "private" ? "VPC" : "標準")}
                　{g.ai_usage.model} ・{" "}
                {g.ai_usage.input_tokens !== undefined && (
                  <span>
                    入力 {g.ai_usage.input_tokens} / 出力{" "}
                    {g.ai_usage.output_tokens} tokens ・{" "}
                  </span>
                )}{" "}
                {g.ai_usage.provider === "codex" ? "CLI" : "API"}{" "}
                {g.ai_usage.api_attempts} 回 ・ 推定 {g.inferred?.length || 0}{" "}
                件　
                {g.ai_usage.cache_hit
                  ? "キャッシュ利用"
                  : g.ai_usage.estimated_usd
                    ? "推定 USD " + g.ai_usage.estimated_usd
                    : ""}{" "}
                {skippedApi &&
                  "補助解析を停止しました。診断を確認してください。"}
              </div>
            )}
            <div
              className={
                tab === 0
                  ? "tools resource-tools diagram-tools"
                  : tab === 1
                    ? "tools resource-tools"
                    : "tools"
              }
            >
              <h2>
                {tab === 1 && <ListIcon name="list" />}
                {
                  [
                    names[mode] + "構成図",
                    "リソース一覧",
                    "履歴比較",
                    "診断",
                    "AWS 照合",
                    "AI 推定",
                  ][tab]
                }
              </h2>
              <span>
                {tab === 1 ? (
                  <b role="status">
                    {rows.length} / {nodes.length} 件
                  </b>
                ) : (
                  nodes.length + " リソース"
                )}
                {"　/　"}
                {g.code_operations.length} コード操作
              </span>
              {tab < 2 && repos.length > 0 && (
                <select
                  aria-label="リポジトリ"
                  value={repository}
                  onChange={(e) => {
                    const v = e.target.value;
                    filterRepo(v);
                    setDiagramFilter(noFilter);
                    setListFilter((current) => ({
                      ...noFilter,
                      query: current.query,
                    }));
                    pick(
                      Object.values(g.nodes).find(
                        (x) => !v || x.repository === v,
                      )?.id || "",
                    );
                  }}
                >
                  <option value="">全リポジトリ</option>
                  {repos.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </select>
              )}
              {g.targets && (
                <select
                  aria-label="AWS 対象"
                  value={targetIndex}
                  onChange={(e) => choose(+e.target.value)}
                >
                  {g.targets.map((t, i) => (
                    <option key={i} value={i}>
                      {t.account} / {t.region} {t.error ? "・未取得" : ""}
                    </option>
                  ))}
                </select>
              )}
              {tab === 0 && !shared && (
                <select
                  aria-label="構成図の種類"
                  value={mode}
                  onChange={(e) => {
                    const k = Number(e.target.value);
                    changeMode(k);
                    setDiagramFilter(noFilter);
                    show(
                      [6, 7, 8, 9, 10].includes(k) ||
                        ([0, 1, 2].includes(k) &&
                          g.edges.some(
                            (edge) => edge.rule_id === "terraform.expression",
                          )),
                    );
                  }}
                >
                  {names.map((name, i) => (
                    <option key={i} value={i}>
                      {name}
                    </option>
                  ))}
                </select>
              )}
              {tab === 0 && !shared && mode <= 1 && (
                <>
                  <select
                    aria-label="構成図の詳細度"
                    value={depth}
                    onChange={(e) => {
                      setDepth(+e.target.value);
                      setDiagramFilter(noFilter);
                      pick("");
                    }}
                  >
                    {levels.map((name, i) => (
                      <option key={i} value={i + 1}>
                        Lv.{i + 1} {name}
                      </option>
                    ))}
                  </select>
                  <small>
                    {nodes.length} 表示 ／{" "}
                    {placement
                      ? Object.values(placement.nodes).filter(
                          (x) => mode === 0 || x.type.startsWith("AWS::"),
                        ).length +
                        Object.keys(editor.data.external || {}).filter(
                          (id) => !hidden.has(id) && !placement.nodes[id],
                        ).length
                      : Object.keys(edited?.nodes || {}).length}{" "}
                    件
                    {filtering
                      ? " ・ 全階層を検索中"
                      : placement
                        ? " ・ 配置と主要経路"
                        : depth === 1
                          ? " ・ ? 条件未確定"
                          : ""}
                  </small>
                </>
              )}
              {tab === 0 && !shared && !placement && (
                <label>
                  <input
                    type="checkbox"
                    checked={dep}
                    onChange={(e) => show(e.target.checked)}
                  />{" "}
                  作成依存を表示
                </label>
              )}
              {tab === 0 && g.cfn && (
                <>
                  <label>
                    <input
                      type="checkbox"
                      checked={inactive}
                      onChange={(e) => showInactive(e.target.checked)}
                    />
                    無効も表示
                  </label>
                  {Object.keys(g.nodes).some((id) =>
                    g.nodes[id].stack_id?.includes("/"),
                  ) && (
                    <>
                      <label>
                        <input
                          type="checkbox"
                          disabled={depth <= 2 && !filtering}
                          checked={stacks}
                          onChange={(e) => groupStacks(e.target.checked)}
                        />
                        スタック枠
                      </label>
                      <select
                        aria-label="スタックを絞り込み"
                        value={stack}
                        onChange={(e) => {
                          pickStack(e.target.value);
                          setDiagramFilter(noFilter);
                          pick(
                            Object.values(g.nodes).find(
                              (n) =>
                                (!e.target.value ||
                                  n.stack_id === e.target.value) &&
                                (inactive || n.state !== "false"),
                            )?.id || "",
                          );
                        }}
                      >
                        <option value="">全スタック</option>
                        {Array.from(
                          new Set(
                            Object.values(g.nodes)
                              .map((n) => n.stack_id)
                              .filter(
                                (id): id is string =>
                                  !!id && !!g.cfn?.[id.split("/")[0]],
                              ),
                          ),
                        )
                          .sort()
                          .map((id) => (
                            <option key={id} value={id}>
                              {id.split("__").pop()}
                            </option>
                          ))}
                      </select>
                    </>
                  )}
                </>
              )}
              {tab === 0 && !!g.inferred?.length && (
                <label>
                  <input
                    type="checkbox"
                    checked={inferred}
                    onChange={(e) => showInferred(e.target.checked)}
                  />{" "}
                  推定を表示
                </label>
              )}
              {tab === 0 && filtered?.summary && (
                <small>
                  {filtered.total} 件を集約中（250件以下で詳細表示）
                </small>
              )}
              {tab === 0 &&
                !filtered?.summary &&
                depth !== 1 &&
                editor.tools(subset || g, lines, sel)}
              {tab === 0 && (
                <ResourceTools
                  diagram
                  sort={listSort}
                  nodes={diagramCandidates}
                  filter={diagramFilter}
                  change={setDiagramFilter}
                />
              )}
              {tab === 1 && (
                <ResourceTools
                  sort={listSort}
                  nodes={nodes}
                  filter={listFilter}
                  change={setListFilter}
                />
              )}
              {tab === 2 && (
                <label>
                  比較元　
                  <select
                    value={base}
                    onChange={(e) => setBase(+e.target.value)}
                  >
                    <option value={0}>履歴を選択</option>
                    {options}
                  </select>
                </label>
              )}
            </div>
            {filtering && (
              <div className="resource-tools diagram-conditions">
                <ResourceTags
                  nodes={diagramCandidates}
                  filter={diagramFilter}
                  change={setDiagramFilter}
                />
                <label>
                  <input
                    type="checkbox"
                    checked={nearby}
                    onChange={(e) => includeNearby(e.target.checked)}
                  />{" "}
                  直接の接続先も表示
                </label>
              </div>
            )}
            {tab < 2 ? (
              <main
                style={
                  collapsibleDetails && !n
                    ? { gridTemplateColumns: "minmax(0,1fr)" }
                    : undefined
                }
              >
                {tab === 0 ? (
                  nodes.length === 0 && !hasBoundaries ? (
                    <p role="status">
                      {filtering
                        ? "条件に一致するリソースがありません。絞り込みや検索条件を変更してください。"
                        : placement
                          ? "主要なリソースがありません。設定は Lv.4 全リソースで確認できます。"
                          : mode === 9
                            ? "AWS 照合で設定変更または指定IDなしとなったリソースがありません。"
                            : "該当するリソースがありません。構成図の種類やリポジトリを変更してください。"}
                    </p>
                  ) : (
                    <Diagram
                      key={depth}
                      placement={filtered?.summary ? undefined : placement}
                      depth={filtering ? 4 : depth}
                      graph={subset || g}
                      editor={editor}
                      selected={n?.id || sel}
                      select={pick}
                      lines={lines}
                    />
                  )
                ) : (
                  <ResourceTable
                    nodes={nodes}
                    rows={rows}
                    sort={listSort}
                    onSort={(next) => {
                      // Keep the current detail open even if it was a fallback after filtering.
                      pick(sel);
                      setListSort(next);
                    }}
                    selected={sel}
                    pick={pick}
                    filter={listFilter}
                    change={setListFilter}
                  />
                )}
                <aside
                  className={tab === 1 ? "resource-detail" : undefined}
                  hidden={collapsibleDetails && !n}
                  key={n?.id}
                >
                  {collapsibleDetails && n && (
                    <button
                      style={{ float: "right" }}
                      onClick={() => pick("")}
                      aria-label="詳細を閉じる"
                    >
                      ×
                    </button>
                  )}
                  {n && (
                    <>
                      <small>
                        {n.type.startsWith("Summary::")
                          ? "SUMMARY"
                          : "RESOURCE"}
                        {n.repository && " / " + n.repository}
                      </small>
                      {n.type.startsWith("Summary::") && (
                        <>
                          <h2>{n.logical_id}</h2>
                          {members && (
                            <p>内訳を選ぶと全リソースで表示します。</p>
                          )}
                        </>
                      )}
                      {members?.slice(0, 250).map((key) => (
                        <button
                          className="rel"
                          key={key}
                          onClick={() => {
                            setDepth(4);
                            pick(key);
                            if (Object.keys(edited?.nodes || {}).length > 250)
                              setDiagramFilter({ ...noFilter, ids: [key] });
                          }}
                        >
                          {edited?.nodes[key].logical_id} ・{" "}
                          {edited?.nodes[key].type.split("::").pop()} →<br />
                          <small>{edited?.nodes[key].source.template}</small>
                        </button>
                      ))}
                      {(members?.length || 0) > 250 && (
                        <p>先頭250件を表示中です。名前で絞り込めます。</p>
                      )}
                      {!n.type.startsWith("Summary::") && (
                        <h2>
                          {tab === 1 && <ResourceIcon type={n.type} />}
                          {n.annotation?.label || n.logical_id}
                        </h2>
                      )}
                      {n.annotation?.label && <code>{n.logical_id}</code>}
                      {n.annotation?.note && (
                        <p style={{ whiteSpace: "pre-wrap" }}>
                          {n.annotation.note}
                        </p>
                      )}
                      {!snapshot && g.nodes[sel] && n.id === sel && (
                        <details key={sel + id} className="editor">
                          <summary>表示名・コメントを編集</summary>
                          <form
                            onSubmit={async (e) => {
                              e.preventDefault();
                              const form = e.currentTarget;
                              const fields = new FormData(form);
                              try {
                                const annotation = await api<Annotation>(
                                  "runs/" + id + "/annotation",
                                  "PUT",
                                  {
                                    node: sel,
                                    label: fields.get("label"),
                                    note: fields.get("note"),
                                  },
                                );
                                setG((prev) =>
                                  prev && prev === raw
                                    ? {
                                        ...prev,
                                        nodes: {
                                          ...prev.nodes,
                                          [sel]: { ...n, annotation },
                                        },
                                      }
                                    : prev,
                                );
                                form
                                  .closest("details")
                                  ?.removeAttribute("open");
                              } catch (err) {
                                alert(String(err));
                              }
                            }}
                          >
                            <label>
                              表示名
                              <input
                                name="label"
                                maxLength={80}
                                defaultValue={n.annotation?.label}
                              />
                            </label>
                            <label>
                              コメント
                              <textarea
                                name="note"
                                rows={3}
                                maxLength={1000}
                                defaultValue={n.annotation?.note}
                              />
                            </label>
                            <p>
                              全履歴と再解析後に反映されます。空欄で元に戻せます。
                            </p>
                            <button>保存</button>
                          </form>
                        </details>
                      )}
                      {!n.type.startsWith("Summary::") && <p>{n.type}</p>}
                      {n.instance_count !== undefined && (
                        <p>静的なインスタンス数　{n.instance_count}</p>
                      )}
                      {n.stack_id && g.cfn && (
                        <p>
                          {n.stack_id.split("__").pop()} ・{" "}
                          {n.state === "false"
                            ? "無効"
                            : n.state === "unknown"
                              ? "条件未確定"
                              : "有効"}
                        </p>
                      )}
                      {n.bootstrap && (
                        <p>
                          UserData（{n.bootstrap.line || "?"} 行）・{" "}
                          {n.bootstrap.operations.join(" / ")}
                        </p>
                      )}
                      {tab === 0 &&
                        n.id === sel &&
                        g.nodes[sel] &&
                        repoNodes.length > 15 && (
                          <button
                            onClick={() => {
                              includeNearby(true);
                              setDiagramFilter({ ...noFilter, ids: [n.id] });
                            }}
                          >
                            このリソースと接続先に絞る
                          </button>
                        )}
                      {!n.type.startsWith("Summary::") && (
                        <>
                          {" "}
                          <h3>{tab === 1 && <ListIcon name="file" />}定義元</h3>
                          <code>
                            {n.source.template}:{n.source.line ?? "?"}
                          </code>
                        </>
                      )}
                      {Object.entries(n.expected || {}).map(([k, v]) => (
                        <p key={k}>
                          {k}　{String(v)}
                        </p>
                      ))}
                      {state && n.id === sel && (
                        <p>
                          AWS 構成　
                          <b>
                            {state.instances
                              ? "個別照合 " + state.instances.length + " 件"
                              : status[state.status]}
                          </b>
                        </p>
                      )}
                      {g.inferred?.map((op, index) =>
                        op.from === n.id || op.to === n.id ? (
                          <div className="review" key={index}>
                            <h3>
                              {op.review_edge
                                ? "AI が確認した条件付き関係"
                                : "AI 推定"}
                              　{op.operation}
                            </h3>
                            <p>
                              {short(op.from)} → {short(op.to)}
                              <br />
                              {op.file}:{op.line}
                            </p>
                            <label>
                              判定　
                              <select
                                aria-label={"推定の判定 " + (index + 1)}
                                value={op.decision || "pending"}
                                disabled={saving || !!snapshot}
                                onChange={(e) => review(index, e.target.value)}
                              >
                                <option value="pending">未確認</option>
                                <option value="approved">
                                  承認（推定のまま表示）
                                </option>
                                <option value="rejected">却下（非表示）</option>
                              </select>
                            </label>
                          </div>
                        ) : null,
                      )}
                      {relatedSettings.length > 0 && (
                        <details open>
                          <summary>
                            配置・関連設定（{relatedSettings.length}）
                          </summary>
                          {relatedSettings.map((item) => (
                            <button
                              className="rel"
                              key={item.id}
                              onClick={() => {
                                setDepth(4);
                                pick(item.id);
                                if (Object.keys(placement!.nodes).length > 250)
                                  setDiagramFilter({
                                    ...noFilter,
                                    ids: [item.id],
                                  });
                              }}
                            >
                              {item.annotation?.label || item.logical_id} ・{" "}
                              {item.type.split("::").pop()}
                              <br />
                              <small>Lv.4 で表示 →</small>
                            </button>
                          ))}
                        </details>
                      )}
                      <h3>
                        {tab === 1 && <ListIcon name="links" />}接続と根拠
                      </h3>
                      {lines
                        .filter((x) => [x.a, x.b].includes(n.id))
                        .map((x, i) => {
                          const dest = x.a === n.id ? x.b : x.a;
                          return (
                            <button
                              className="rel"
                              key={i}
                              onClick={() => {
                                if (
                                  tab === 1 &&
                                  !rows.some((row) => row.id === dest)
                                )
                                  setListFilter(noFilter);
                                pick(dest);
                              }}
                            >
                              {tab === 1 && subset?.nodes[dest] && (
                                <ResourceIcon type={subset.nodes[dest].type} />
                              )}
                              {x.a === n.id ? "→ 依存先" : "← 依存元"}{" "}
                              {subset?.nodes[dest]?.annotation?.label ||
                                subset?.nodes[dest]?.logical_id ||
                                short(dest)}
                              <br />
                              <b>{x.label}</b> {x.src || x.evidence}
                            </button>
                          );
                        })}
                      {tab === 1 && (
                        <button
                          onClick={() => {
                            pick(n.id);
                            setDiagramFilter(noFilter);
                            setDepth(4);
                            view(0);
                          }}
                        >
                          構成図で確認 →
                        </button>
                      )}
                    </>
                  )}
                </aside>
              </main>
            ) : (
              <article>
                {tab === 4 && g.inventory && (
                  <>
                    <h2>
                      AWS　{g.inventory.account} / {g.inventory.region}
                    </h2>
                    <p>
                      取得 {g.inventory.items.length} 件　API{" "}
                      {g.inventory.calls} 回{" "}
                      {g.inventory.cached && "・キャッシュ利用"}
                    </p>
                  </>
                )}
                {tab === 5 ? (
                  g.inferred?.length ? (
                    g.inferred.map((op, i) => (
                      <button
                        className="rel"
                        key={i}
                        onClick={() => {
                          filterRepo("");
                          setDiagramFilter(noFilter);
                          setDepth(4);
                          pick(op.from);
                          view(0);
                        }}
                      >
                        <b>
                          {op.decision === "approved"
                            ? "承認"
                            : op.decision === "rejected"
                              ? "却下"
                              : "未確認"}
                        </b>
                        　{short(op.from)} → {short(op.to)} ・ {op.operation}　
                        {op.file}:{op.line}
                      </button>
                    ))
                  ) : (
                    "この解析結果にAIの推定はありません。"
                  )
                ) : tab === 4 ? (
                  g.comparison ? (
                    <>
                      <h2>
                        {g.inventory
                          ? "取得したAWS構成との比較"
                          : "保存済みスナップショットとの比較"}
                      </h2>
                      <p>
                        設定変更{" "}
                        {
                          g.comparison.filter(
                            (x) =>
                              x.status === "changed" ||
                              x.instances?.some((i) => i.status === "changed"),
                          ).length
                        }{" "}
                        件　・　薄い橙色のノードは設定変更を示します。
                      </p>
                      {g.comparison.map((x) => (
                        <button
                          key={x.node}
                          className="rel"
                          onClick={() => {
                            filterRepo("");
                            setDiagramFilter(noFilter);
                            setDepth(4);
                            pick(x.node);
                            view(0);
                          }}
                        >
                          <b>
                            {x.instances
                              ? "Plan 個別照合 " + x.instances.length + " 件"
                              : status[x.status]}
                          </b>
                          　{short(x.node)}{" "}
                          {x.instances?.map((i, index) => (
                            <div key={index}>
                              {i.id || "未確定"} ・ {status[i.status]}
                              {Object.entries(i.changes).map(([field, d]) => (
                                <div key={field}>
                                  {field}　
                                  {snapshot
                                    ? "変更あり"
                                    : String(d.design) +
                                      " → " +
                                      String(d.actual)}
                                </div>
                              ))}
                            </div>
                          ))}
                          {Object.entries(x.changes).map(([field, d]) => (
                            <div key={field}>
                              {field}　
                              {snapshot
                                ? "変更あり"
                                : String(d.design) + " → " + String(d.actual)}
                            </div>
                          ))}
                        </button>
                      ))}
                    </>
                  ) : g.inventory ? null : current?.error ? (
                    "この対象の取得に失敗しました。認証先と診断欄を確認してください。"
                  ) : snapshot ? (
                    "このファイルにAWS照合結果はありません。"
                  ) : (
                    "AWS・AI 設定から取得・照合できます。"
                  )
                ) : tab === 2 ? (
                  !base ? (
                    "比較元となる別の解析履歴を選択してください。"
                  ) : error ? null : diff.length ? (
                    diff.map((d, i) => (
                      <p key={i}>
                        <b>
                          {
                            (
                              {
                                added: "追加",
                                removed: "削除",
                                changed: "変更",
                              } as Record<string, string>
                            )[d.status]
                          }
                        </b>
                        　{d.key.map(short).join(" / ")}
                        <br />
                        {d.before} → {d.after}
                      </p>
                    ))
                  ) : (
                    "比較対象の構成に変更はありません。"
                  )
                ) : g.diagnostics.length ? (
                  g.diagnostics.map((d, i) => (
                    <p key={i}>
                      {d.code}　{d.scope}
                    </p>
                  ))
                ) : (
                  "診断項目はありません。"
                )}
                {tab === 4 && g.inventory && (
                  <details open>
                    <summary>取得したリソース</summary>
                    {g.inventory.unmanaged_candidates && (
                      <details>
                        <summary>
                          管理外候補 {g.inventory.unmanaged_candidates.length}{" "}
                          件（未照合を含む）
                        </summary>
                        {g.inventory.unmanaged_candidates.map((x) => (
                          <p key={x.type + x.id}>
                            {x.type} ・ {x.id}
                          </p>
                        ))}
                      </details>
                    )}
                    {g.comparison?.map((x) => (
                      <p key={x.node}>
                        {short(x.node)} ・ {x.via || "未照合"} {x.id}{" "}
                        {x.candidates?.length
                          ? "タグ・競合候補 " + x.candidates.join(", ")
                          : ""}
                      </p>
                    ))}
                    {g.inventory.items.map((x) => (
                      <p key={x.type + x.id}>
                        <b>{x.type}</b>
                        <code>{x.id}</code>
                        {Object.entries(x.properties).map(([k, v]) => (
                          <span key={k}>
                            {k}: {String(v)}　
                          </span>
                        ))}
                      </p>
                    ))}
                  </details>
                )}
              </article>
            )}
            <footer>
              青は通信、緑はデータ操作、橙は送信、紫はイベント、灰は構成上の関係です。通信実績は未確認です。
            </footer>
          </>
        )
      )}
    </>
  );
}
const root = document.getElementById("root")!;
createRoot(root).render(root.dataset.launcher === "1" ? <Projects /> : <App />);
