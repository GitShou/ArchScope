import { DiagnosticPanel, useDiagnosticCursor } from "./DiagnosticPanel";
import { comparisonCounts } from "./analysisSummary";
import { AnalysisNotice } from "./AnalysisNotice";
import { AnalysisGuide } from "./AnalysisGuide";
import { Operations } from "./Operations";
import { useDownload } from "./useDownload";
import { DesignExport, useDocuments } from "./DesignExport";
import { RunDiff } from "./RunDiff";
import { graphStacks, resourceContext } from "./stackLabels";
import { drawing, listLinks } from "./documentData";
import { displayPositions } from "./export";
import { AwsResource, AwsDifference } from "./AwsDifference";
import { ConnectionExplorer, type ConnectionView } from "./ConnectionExplorer";
import { DiagramWorkspace } from "./DiagramWorkspace";
import {
  layoutSignature,
  calculateLayout,
  visibleLayout,
  type BeforeHide,
} from "./diagramScene";
import { HiddenCards, HideSelection } from "./HiddenCards";
import { componentLabel, settingsFor } from "./physical";
import { dashPattern, project, type Level } from "./share";
import {
  downloadHtml,
  localGraph,
  sharedSnapshot,
  type Snapshot,
} from "./standalone";
import { captureCamera } from "./ZoomCanvas";
import { downloadFigure, bindLayout } from "./export";
import { NetworkPanel } from "./NetworkPanel";
import { ZoomCanvas } from "./ZoomCanvas";
import { useState, useEffect, useRef, useMemo, useCallback } from "react";
import { createRoot } from "react-dom/client";
import { NodeName, fitText, Frames, icon, color, type Layout } from "./layout";
import "./style.css";
import { Settings, request as api } from "./settings";
import { providers } from "./settingsDraft";
import "./settings.css";
import {
  ResourceTools,
  DiagramVisibility,
  ResourceTable,
  ListIcon,
  ResourceIcon,
} from "./ResourceList";
import { resourceRows } from "./resourceRows";
import { defaultResourceSort } from "./resourceSort";
import {
  filterCount,
  noFilter,
  type ResourceFilter,
} from "./resourceFilter";
import { names } from "./views";
import { destination, prepareView } from "./viewModel";
import { useEdits } from "./edit";
import { clear, selectCards, type Pos } from "./editModel";
import { position, pinSelectionAt } from "./position";
import { Parameters, type Inputs } from "./cloudformation";
import { levels, sharedLevels } from "./levels";
import { bundleRoutes } from "./bundles";
import { positioner } from "./relations";
import { instanceGraph } from "./instances";
import { usageText } from "./usage";
import {
  InvestigationHistory,
  ModelUsage,
  ReviewCard,
  ReviewList,
} from "./InvestigationPanel";
import "./investigation.css";
import type { Annotation, Graph, Link } from "./model";
import { GuideLink } from "./GuideLink";
import { Projects } from "./projects";
import { SourcePanel } from "./SourcePanel";
import { sourceLocation, type SourceStep } from "./sourceAnalysis";
import { useAnalysis, runStamp } from "./useAnalysis";
import {
  useDiagramChoice,
  useSourceCursor,
  RunLabels,
  projectRunLabels,
  emptySource,
} from "./runNavigation";

const roleNames: Record<string, string> = {
  application: "アプリ",
  infrastructure: "インフラ",
  library: "ライブラリ",
  delivery: "配布・ビルド",
};
const short = (s: string) => s.split("#").pop()!;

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
  connection,
  mode,
  beforeHide,
  placement,
  depth,
  graph,
  select,
  selected,
  selectedCards,
  clearSelection,
  rendered,
  editor,
  lines,
}: {
  graph: Graph;
  connection?: ConnectionView;
  beforeHide?: BeforeHide;
  mode: number;
  placement?: Graph;
  depth: number;
  select: (v: string, extend: boolean) => void;
  selected: string;
  selectedCards: string[];
  clearSelection?: () => void;
  rendered?: Layout;
  editor: ReturnType<typeof useEdits>;
  lines: Link[];
}) {
  const signature = useMemo(
    () =>
      rendered
        ? ""
        : layoutSignature(graph, lines, mode, depth, placement, beforeHide),
    [graph, lines, depth, placement, mode, rendered, beforeHide],
  );
  const [loaded, set] = useState<{ signature: string; layout?: Layout }>();
  const current = loaded?.signature === signature ? loaded : undefined;
  const base = current?.layout;
  const dragged = useRef(false);
  const [drag, dragging] = useState<{
    id: string;
    x: number;
    y: number;
    origin: Pos;
    ids: string[];
    preview?: Record<string, Pos>;
  }>();
  const fixed = useMemo(
    () => position(base, lines, editor.pins),
    [base, lines, editor.pins],
  );
  const layout = useMemo(
    () =>
      visibleLayout(
        rendered ??
          (drag?.preview
            ? position(base, lines, { ...editor.pins, ...drag.preview })
            : fixed),
        graph,
        beforeHide,
      ),
    [rendered, drag, base, lines, editor.pins, fixed, graph, beforeHide],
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
    if (!base || !fixed) return;
    return pinSelectionAt(
      base,
      fixed,
      drag.ids,
      id,
      {
        x: drag.origin.x + (e.clientX - drag.x) / m.a,
        y: drag.origin.y + (e.clientY - drag.y) / m.d,
      },
      beforeHide ? { nodes: graph.nodes, pins: editor.pins } : undefined,
    );
  }

  const indices = useMemo(
    () => new Map(Object.keys(graph.nodes).map((id, i) => [id, i])),
    [graph.nodes],
  );
  const changedNodes = useMemo(
    () =>
      new Set(
        graph.comparison
          ?.filter(
            (d) =>
              d.status === "changed" ||
              d.instances?.some((i) => i.status === "changed"),
          )
          .map((d) => d.node),
      ),
    [graph.comparison],
  );
  useEffect(() => {
    if (!signature) return;
    let alive = true;
    dragging(undefined);
    calculateLayout(signature)
      .then((g) => {
        if (alive) set({ signature, layout: g });
      })
      .catch(() => {
        if (alive) set({ signature });
      });
    return () => {
      alive = false;
    };
  }, [signature]);
  if (!layout)
    return (
      <p>
        {current
          ? "配置できません。リソース一覧を確認してください。"
          : "配置を計算中…"}
      </p>
    );
  const largeConnection = !!connection && !!rendered;
  const { branches, sources, targets, outlines } = bundleRoutes(
    layout,
    lines,
    selected,
  );
  const place = positioner(
    Object.values(layout.pos),
    layout.w - 20,
    layout.h - 20,
    layout.frames,
  );
  return (
    <ZoomCanvas
      key={
        connection && rendered
          ? JSON.stringify(Object.keys(graph.nodes))
          : undefined
      }
      layout={layout}
      selected={selected}
      connection={connection}
      camera={connection ? undefined : initial?.camera}
      allHidden={!!beforeHide && !Object.keys(graph.nodes).length}
      onBackgroundClick={clearSelection}
    >
      <svg
        textRendering="geometricPrecision"
        ref={(el) => {
          if (el) bindLayout(el, layout, Object.keys(graph.nodes));
        }}
        viewBox={`-20 -20 ${layout.w} ${layout.h}`}
      >
        <defs>
          <marker
            id={connection ? "connection-arr" : "arr"}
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
            largeConnection ||
            (placement &&
              /^(転送|通信|データアクセス|イベント)$/.test(caption));
          const stroke =
            placement && line.label.includes("転送") ? "#1268bd" : color(line);
          const branch = branches.get(i);
          const trunk = branch?.trunk;
          const hide = branch ? !trunk : compact;
          const label = trunk
            ? (compact ? "" : caption + " ") + "×" + trunk.count
            : caption;
          const { x, y, textLength } = hide
            ? { ...path[0], textLength: undefined }
            : place(trunk?.arrow ?? path, label);
          const draw = (points: typeof path, arrow: boolean) => (
            <polyline
              fill="none"
              strokeDasharray={dashPattern(line)}
              stroke={stroke}
              strokeWidth="2"
              points={points.map((p) => p.x + "," + p.y).join(" ")}
              markerEnd={
                arrow
                  ? connection
                    ? "url(#connection-arr)"
                    : "url(#arr)"
                  : undefined
              }
            />
          );
          return (
            <g key={i} data-edge={i} data-count={trunk?.count}>
              {largeConnection && (
                <title>{trunk ? caption + " ×" + trunk.count : caption}</title>
              )}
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
                textLength={textLength}
                lengthAdjust="spacingAndGlyphs"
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
          const marked = selectedCards.includes(id);
          const border = marked
            ? "#05897c"
            : target
              ? targetColor
              : source
                ? sourceColor
                : undefined;
          const changed = changedNodes.has(id);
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
              aria-pressed={marked}
              aria-label={n.annotation?.label || n.logical_id}
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  select(id, e.ctrlKey || e.shiftKey || e.metaKey);
                }
              }}
              transform={`translate(${p.x} ${p.y})`}
              onClick={(e) => {
                if (!dragged.current || e.detail === 0)
                  select(id, e.ctrlKey || e.shiftKey || e.metaKey);
              }}
              onPointerDown={(e) => {
                dragged.current = false;
                if (!editor.ready || n.type.startsWith("Summary::")) return;
                if (e.button !== 0) return;
                e.currentTarget.setPointerCapture(e.pointerId);
                dragging({
                  id,
                  x: e.clientX,
                  y: e.clientY,
                  origin: p,
                  ids: marked ? selectedCards : [id],
                });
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
                if (
                  drag &&
                  Math.hypot(e.clientX - drag.x, e.clientY - drag.y) > 4
                )
                  dragged.current = true;
                dragging(undefined);
                if (dest) {
                  editor.pin(dest);
                }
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
                    strokeWidth={marked ? 3 : 1.5}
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
                    lengthAdjust="spacingAndGlyphs"
                    textLength={fitText(componentLabel(n), 186, 13)}
                    textAnchor="middle"
                    fontSize="13"
                    fill="#38526b"
                  >
                    {componentLabel(n)}
                  </text>
                  <NodeName
                    name={n.annotation?.label || n.logical_id}
                    physical
                  />
                </>
              ) : (
                <>
                  <rect
                    width="200"
                    height="86"
                    rx="5"
                    stroke={border ?? "#c6d3df"}
                    strokeWidth={marked ? 3 : border ? 1.75 : 1}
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
                  <text
                    x="49"
                    y="28"
                    fill={tone}
                    fontSize="13"
                    textLength={fitText(
                      n.type.split("::").pop()?.slice(0, 19) || "",
                      141,
                      13,
                    )}
                    lengthAdjust="spacingAndGlyphs"
                  >
                    {n.type.split("::").pop()?.slice(0, 19)}
                  </text>
                  <NodeName name={n.annotation?.label || n.logical_id} />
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
  const [dark, toggle] = useState(() => {
    try {
      return (
        snapshot?.dark ?? localStorage.getItem("archscope-theme") === "dark"
      );
    } catch {
      return false;
    }
  });
  useEffect(() => {
    document.body.classList.toggle("night", dark);
    if (snapshot) return;
    try {
      localStorage.setItem("archscope-theme", dark ? "dark" : "light");
    } catch {
      // The current theme still works when browser storage is unavailable.
    }
  }, [dark]);
  const [error, alert] = useState("");
  const [tab, view] = useState(0);
  const [cfn, editCfn] = useState<Inputs>({});
  const {
    history: h,
    id,
    setId,
    base,
    setBase,
    job,
    busy,
    run,
    runLocal,
    onSaved,
    monitorError,
    checking,
    reconnect,
    cancel,
  } = useAnalysis(!!snapshot, cfn, alert, view);
  const analysisBlocked = busy || checking || !!monitorError;
  const source = useSourceCursor(h.view_key, id);
  const diagnosticCursor = useDiagnosticCursor(h.view_key, id);
  const [loadedGraph, setG] = useState<Graph | undefined>(snapshot?.graph),
    [loadedId, setLoadedId] = useState(id),
    [selection, selectDiagram] = useState(initial?.sel ?? ""),
    [rowSelection, selectRow] = useState(initial?.sel ?? ""),
    [listFilter, setListFilter] = useState(noFilter),
    [listSort, setListSort] = useState(defaultResourceSort);
  const raw = loadedId === id ? loadedGraph : undefined;
  const [loadFailure, setLoadFailure] = useState<{
    id: number;
    message: string;
  }>();
  const [retryLoad, reloadGraph] = useState(0);
  const [extraCards, setExtraCards] = useState<string[]>([]);
  const [sourceSite, setSourceSite] = useState<SourceStep>();
  const pick = useCallback((id: string) => {
    setExtraCards([]);
    selectDiagram(id);
    selectRow(id);
  }, []);
  const [dep, show] = useState(initial?.dep ?? false);
  useEffect(() => {
    if (!id || snapshot) return;
    let alive = true;
    setG(undefined);
    setLoadFailure(undefined);
    alert("");
    api<Graph>("runs/" + id)
      .then((data) => {
        if (alive) {
          setLoadedId(id);
          setG(data);
          setSourceSite(undefined);
          setListFilter(noFilter);
          pickStack("");
          if (
            Object.keys(data.nested_templates || {}).length ||
            data.edges.some((e) => e.rule_id === "terraform.expression")
          )
            show(true);
          choose(0);
          filterRepo("");
          setFocusFilter(noFilter);
          setHide(noFilter);
          pick("");
        }
      })
      .catch((e) => {
        if (alive) setLoadFailure({ id, message: e.message });
      });
    return () => {
      alive = false;
    };
  }, [id, retryLoad]);
  const [projects, manage] = useState(false);
  const [dialog, setDialog] = useState(false);
  const [inactive, showInactive] = useState(initial?.inactive ?? false);
  const [stacks, groupStacks] = useState(initial?.stacks ?? true);
  const [stack, pickStack] = useState(initial?.stack ?? "");
  const [settings, configure] = useState(false);
  const [diagnosticFocus, focusDiagnostic] = useState<{
    node: string;
    label: string;
  }>();
  const [targetIndex, choose] = useState(initial?.targetIndex ?? 0);
  const [repository, filterRepo] = useState(initial?.repository ?? "");
  const current = raw?.targets?.[targetIndex];
  const [expandTF, setExpandTF] = useState(initial?.expandTF ?? false);
  const hasTF = useMemo(
    () =>
      Object.values(raw?.nodes ?? {}).some((n) => n.tf_instances !== undefined),
    [raw],
  );
  const targetGraph = useMemo(
    () =>
      current && raw
        ? {
            ...raw,
            inventory: current.inventory,
            comparison: current.comparison,
          }
        : raw,
    [current, raw],
  );
  const instanceView = expandTF && hasTF;
  const expanding = tab === 0 && instanceView;
  const g = useMemo(
    () => (targetGraph && expanding ? instanceGraph(targetGraph) : targetGraph),
    [targetGraph, expanding],
  );
  const {
    labels: stackLabels,
    repositories: stackRepositories,
    choices: allStacks,
  } = useMemo(() => graphStacks(g), [g]);
  const stackChoices = useMemo(
    () =>
      repository
        ? allStacks.filter(
            ([id]) => stackRepositories.get(id.split("/")[0]) === repository,
          )
        : allStacks,
    [allStacks, stackRepositories, repository],
  );
  const hasChildren = stackChoices.some(([id]) => id.includes("/"));
  const repos = useMemo(
    () =>
      Array.from(
        new Set(
          Object.values(g?.nodes || {})
            .map((n) => n.repository)
            .filter(Boolean),
        ),
      ),
    [g],
  );
  const skippedCodex = g?.diagnostics.find((d) => d.code === "CODEX_SKIPPED");
  function resourceLabel(id: string) {
    const node = g?.nodes[id];
    const name = node?.logical_id || short(id);
    return [node && resourceContext(node, stackLabels), name]
      .filter(Boolean)
      .join(" / ");
  }
  const skippedApi = g?.diagnostics.find((d) =>
    ["BEDROCK_SKIPPED", "OPENAI_SKIPPED"].includes(d.code),
  );
  const invalidAI = g?.diagnostics.find(
    (d) => d.code === "AI_SETTINGS_INVALID",
  );
  const failedTargets = g?.diagnostics.filter(
    (d) => d.code === "AWS_TARGET_FAILED",
  );
  const hasAWS = !!(
    g?.inventory ||
    g?.comparison ||
    raw?.targets?.length ||
    failedTargets?.length
  );
  const hasAI = !!(
    h.active_provider ||
    g?.ai_usage ||
    g?.inferred?.length ||
    g?.investigation ||
    invalidAI
  );
  useEffect(() => {
    if (!snapshot && g && ((tab === 4 && !hasAWS) || (tab === 5 && !hasAI)))
      view(0);
  }, [g, tab, hasAWS, hasAI]);
  const [mode, changeMode] = useState(initial?.mode ?? 0);
  const [choice, setDepth] = useState<number | undefined>(initial?.depth);
  const resourceCount = useMemo(
    () => Object.keys(g?.nodes || {}).length,
    [g?.nodes],
  );
  const depth =
    tab === 0 && mode <= 1
      ? (choice ??
        (!shared && resourceCount > 60 && resourceCount <= 250 ? 1 : 4))
      : 4;
  const [inferred, showInferred] = useState(initial?.inferred ?? true);
  function scopeOf(kind: number, repo: string, individual = instanceView) {
    return JSON.stringify([
      individual ? "archscope-instances-v1" : "archscope-layout-v1",
      h.view_key,
      kind,
      repo,
    ]);
  }
  function embeddedEdit(kind: number, repo: string, individual = instanceView) {
    if (!snapshot) return undefined;
    return initial?.mode === kind &&
      initial.repository === repo &&
      !!initial.expandTF === individual
      ? initial.edit
      : null;
  }
  const editScope = scopeOf(mode, repository);
  const diagramChoice = useDiagramChoice(editScope, id);
  const editor = useEdits(
    editScope,
    String(depth),
    embeddedEdit(mode, repository),
    !snapshot && !!h.server_edits,
  );
  const [hide, setHide] = useState<ResourceFilter>(initial?.hide ?? noFilter);
  const [nearby, includeNearby] = useState(initial?.nearby ?? false);
  const [focusFilter, setFocusFilter] = useState<ResourceFilter>({
    excludedServices: initial?.excludedServices ?? [],
    query: initial?.narrow ?? "",
    types: initial?.resourceTypes ?? [],
    ids: initial?.resourceIds ?? [],
  });
  const diagram = tab === 0;
  const traversalRoot = diagram && mode === 10 ? selection : "";
  const options = useMemo(
    () => ({
      diagram,
      mode,
      depth,
      repository,
      stacks,
      stack,
      inactive,
      inferred,
      dep,
      nearby,
      selection: traversalRoot,
      filter: focusFilter,
      hide,
      edit: editor.data,
      sharedLinks: snapshot?.sharedLinks,
    }),
    [
      diagram,
      mode,
      depth,
      repository,
      stacks,
      stack,
      inactive,
      inferred,
      dep,
      nearby,
      traversalRoot,
      focusFilter,
      hide,
      editor.data,
    ],
  );
  const {
    filtering,
    beforeHide,
    placement,
    edited,
    diagramCandidates,
    filtered,
    subset,
    nodes,
    lines,
    members: groupsById,
  } = useMemo(() => prepareView(g, options), [g, options]);
  const listing = useMemo(
    () => (tab === 1 ? resourceRows(nodes, listFilter) : undefined),
    [tab, nodes, listFilter],
  );
  const exportRows = listing?.exportRows ?? nodes;
  const rows = useMemo(
    () => listing?.display(listSort) ?? nodes,
    [listing, listSort, nodes],
  );
  const navigation = useRef(0);
  useEffect(() => {
    // A new source search or route supersedes a pending jump to its diagram.
    navigation.current++;
  }, [source.cursor]);
  useEffect(() => {
    navigation.current++;
    setExtraCards([]);
  }, [
    editScope,
    depth,
    tab,
    id,
    targetIndex,
    stack,
    focusFilter,
    hide,
    inactive,
  ]);
  async function openResource(id: string) {
    if (!g) return;
    const individual = instanceView && !g.nodes[id]?.tf_instances;
    if (h.server_edits && !snapshot) {
      const ticket = ++navigation.current;
      const repo = g.nodes[id]?.repository === repository ? repository : "";
      await Promise.all(
        [...new Set([mode, 0])].map((kind) =>
          editor.prepare(scopeOf(kind, repo, individual)),
        ),
      );
      if (ticket !== navigation.current) return;
    }
    const next = destination(g, id, options, (kind, repo) =>
      editor.read(
        scopeOf(kind, repo, individual),
        embeddedEdit(kind, repo, individual),
      ),
    );
    if ("error" in next) {
      alert(next.error);
      return;
    }
    alert("");
    if (repository !== next.repository)
      setListFilter((current) => ({ ...noFilter, query: current.query }));
    setExpandTF(individual);
    filterRepo(next.repository);
    pickStack(next.stack);
    showInactive(next.inactive);
    changeMode(next.mode);
    includeNearby(next.nearby);
    setFocusFilter(next.filter);
    setHide(noFilter);
    setDepth(next.depth);
    pick(id);
    view(0);
  }
  const sel =
    tab === 1
      ? ((rows.find((row) => row.id === rowSelection) ?? rows[0])?.id ?? "")
      : selection;
  const n = subset?.nodes[sel];
  function openSource(step: SourceStep) {
    if (!step.node || !g?.nodes[step.node]) return;
    if (repository && repository !== g.nodes[step.node].repository) {
      filterRepo("");
      setFocusFilter(noFilter);
      setHide(noFilter);
    }
    setListFilter({ ...noFilter, ids: [step.node] });
    setSourceSite(step);
    selectRow(step.node);
    view(1);
  }
  const application = g?.application?.version === 1 ? g.application : undefined;
  const hasFlow = useMemo(
    () =>
      !!n &&
      !!application?.flows.some((flow) =>
        flow.steps.some((step) => step.node === n.id),
      ),
    [n, application],
  );
  const selectedCards = n
    ? [sel, ...extraCards.filter((key) => Object.hasOwn(subset!.nodes, key))]
    : [];
  const allowBatch = depth !== 1 && !filtered?.summary;
  function pickCard(key: string, extend: boolean) {
    const ids = selectCards(selectedCards, key, allowBatch && extend);
    pick(ids[0] ?? "");
    setExtraCards(ids.slice(1));
  }
  const members = n && groupsById?.[n.id];
  // The impact view needs its selected resource as the traversal root.
  const collapsibleDetails = tab === 0 && mode !== 10;
  const relatedSettings = n && placement ? settingsFor(placement, n.id) : [];
  const hasBoundaries =
    !filtering &&
    !beforeHide &&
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
            level === "local" ? raw : projection(),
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
    if (saving || busy) return;
    setSaving(true);
    try {
      const next = await api<Graph>(
        "runs/" + id + "/review/" + index + "?include_graph=true",
        "PUT",
        { decision },
      );
      setG((prev) => (prev === raw ? next : prev));
    } catch (e) {
      alert(String(e));
    } finally {
      setSaving(false);
    }
  }
  const [level, setLevel] = useState<Level>("local");
  const documents = useDocuments(
    JSON.stringify([h.view_key, id, targetIndex, level]),
  );
  const [outputOpen, setOutputOpen] = useState(false);
  const allowGraphExport = level === "local" || diagram;
  const preview = useMemo(() => {
    if (!outputOpen || level === "local") return;
    if (diagram) return project(nodes, lines, level);
    if (tab === 1 && g && !documents.items.length)
      return project(exportRows, listLinks(g, exportRows), level);
  }, [
    outputOpen,
    level,
    diagram,
    nodes,
    lines,
    tab,
    g,
    documents.items.length,
    exportRows,
  ]);
  const previewText = useMemo(
    () => preview && JSON.stringify(preview, null, 2),
    [preview],
  );
  function switchDiagram(kind: number) {
    changeMode(kind);
    show(
      [6, 7, 8, 9, 10].includes(kind) ||
        ([0, 1, 2].includes(kind) &&
          !!g?.edges.some((edge) => edge.rule_id === "terraform.expression")),
    );
  }
  function projection() {
    if (!allowGraphExport) throw Error("構成図で共有範囲を確認してください");
    return preview ?? project(nodes, lines, level);
  }
  const downloads = useDownload(
    JSON.stringify([h.view_key, id, targetIndex, level, tab]),
    exportRows,
    documents.items,
  );
  function saveHtml() {
    if (!raw) return;
    return downloads.start("HTML", (signal) =>
      downloadHtml(
        level === "local"
          ? {
              dark,
              graph: localGraph(raw),
              view: {
                expandTF: instanceView,
                mode,
                depth: choice,
                dep,
                inactive,
                stacks,
                stack,
                repository,
                narrow: focusFilter.query,
                hide,
                resourceTypes: focusFilter.types,
                excludedServices: focusFilter.excludedServices,
                resourceIds: focusFilter.ids,
                nearby,
                inferred,
                targetIndex,
                sel: selection,
                edit: editor.data,
                camera: tab === 0 ? captureCamera() : undefined,
              },
            }
          : sharedSnapshot(projection(), dark, !!g?.metadata?.partial),
        signal,
      ),
    );
  }
  const runLabel = useMemo(() => projectRunLabels(h.runs), [h.runs]);
  const historyOptions = h.runs.map((r) => (
    <option key={r.id} value={r.id} title={"内部 ID " + r.id}>
      {runLabel(r.id)}　{runStamp(r)} {r.partial ? "・部分" : ""}
    </option>
  ));
  return (
    <RunLabels.Provider value={runLabel}>
      {projects && <Projects close={() => manage(false)} />}
      {dialog && g?.cfn && (
        <Parameters
          runId={id}
          schema={g.cfn}
          repositories={stackRepositories}
          initial={cfn}
          close={() => setDialog(false)}
          apply={(next) => {
            editCfn(next);
            setDialog(false);
            void runLocal(next);
          }}
        />
      )}
      {settings && (
        <Settings
          diagnostic={diagnosticFocus}
          cfn={cfn}
          busy={busy}
          job={job}
          cancel={cancel}
          start={run}
          onSaved={onSaved}
          close={() => {
            focusDiagnostic(undefined);
            configure(false);
          }}
        />
      )}
      {!snapshot && (
        <header className="app-header">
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
            {h.config || "自動探索"}
            {h.active_provider && (
              <span className="active-provider">
                通常の解析　{providers[h.active_provider]}
              </span>
            )}
          </small>
          <GuideLink />
          <button disabled={busy || saving} onClick={() => manage(true)}>
            プロジェクト
          </button>
          {g?.cfn && (
            <button
              disabled={analysisBlocked || saving}
              onClick={() => setDialog(true)}
            >
              CFn 解析条件
            </button>
          )}
          <Operations busy={analysisBlocked || saving} stage={job?.stage} />
          <button
            disabled={analysisBlocked || saving}
            onClick={() => configure(true)}
          >
            AWS・AI 設定
          </button>
          <button
            disabled={analysisBlocked || saving || !h.repo}
            onClick={() => run()}
          >
            {busy ? "解析中…" : "▷　解析を実行"}
          </button>
        </header>
      )}
      <nav className={snapshot ? undefined : "app-tabs"}>
        {[
          "構成図",
          "リソース一覧",
          "履歴比較",
          "診断",
          "AWS 照合",
          "AI 推定",
          "ソース解析",
        ].map((t, i) =>
          (
            snapshot
              ? i === 2 || i === 6 || (shared && i > 1)
              : (i === 4 && !hasAWS) || (i === 5 && !hasAI)
          ) ? null : (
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
        {!!id && !snapshot && g && targetGraph && (
          <AnalysisGuide
            key={id}
            graph={targetGraph}
            id={id}
            go={view}
            review={hasAI}
            aws={hasAWS}
            registered={!!h.server_edits}
            mcp={!!h.mcp_enabled}
            busy={analysisBlocked || saving}
            settings={() => configure(true)}
            adjust={() => {
              view(0);
              switchDiagram(0);
              setFocusFilter(noFilter);
              setHide(noFilter);
              setDepth(2);
              filterRepo("");
              pickStack("");
              pick("");
            }}
          />
        )}
        {!!id && !snapshot && (
          <select
            disabled={saving}
            aria-label="解析履歴"
            value={id}
            onChange={(e) => setId(+e.target.value)}
          >
            {historyOptions}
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
        {g && tab !== 6 && !shared && editor.available && (
          <details
            className="download"
            onToggle={(event) => setOutputOpen(event.currentTarget.open)}
          >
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
              {downloads.pending && (
                <p role="status">
                  {downloads.pending}{" "}
                  を作成中です。出力範囲を変更するとダウンロードを中止します。
                </p>
              )}
              {downloads.error && <p role="alert">{downloads.error}</p>}
              <p>
                {level === "local"
                  ? snapshot
                    ? "画面上の変更を別のHTMLファイルとして保存できます。"
                    : "JSONは選択回の全データ（注釈除外）。図は表示名を含みます。"
                  : level === "team"
                    ? "論理名を含みます。12桁の番号は末尾4桁のみ表示。"
                    : "元の名前・定義元・注釈を除外します。"}
              </p>
              {preview && (
                <details>
                  <summary>
                    {diagram ? "共有内容を確認" : "一覧の共有内容を確認"}（
                    {preview.nodes.length}件）
                  </summary>
                  <pre>{previewText}</pre>
                </details>
              )}
              {tab === 0 &&
                (["svg", "png", "drawio"] as const).map((format) => (
                  <button
                    key={format}
                    disabled={
                      !!downloads.pending || (!!beforeHide && !nodes.length)
                    }
                    onClick={() =>
                      downloads.start(format.toUpperCase(), (signal) =>
                        downloadFigure(
                          format,
                          id,
                          projection(),
                          level === "local",
                          signal,
                        ),
                      )
                    }
                  >
                    {format.toUpperCase()}
                  </button>
                ))}
              {!snapshot && allowGraphExport && (
                <button disabled={!!downloads.pending} onClick={download}>
                  JSON
                </button>
              )}
              {!snapshot && (tab === 0 || tab === 1) && (
                <DesignExport
                  downloads={downloads}
                  run={id}
                  documents={documents}
                  level={level}
                  list={tab === 1}
                  current={() =>
                    tab === 1
                      ? drawing(
                          g,
                          exportRows,
                          listLinks(g, exportRows),
                          level,
                          "リソース一覧",
                          4,
                        )
                      : drawing(
                          g,
                          nodes,
                          lines,
                          level,
                          names[mode],
                          depth,
                          displayPositions(),
                        )
                  }
                />
              )}
              {allowGraphExport ? (
                <>
                  <button
                    className="primary"
                    disabled={!!downloads.pending}
                    onClick={saveHtml}
                  >
                    HTML
                  </button>
                  <p>
                    {level === "local"
                      ? "HTMLは選択した解析回の全リソース（非表示を含む）・表示名・定義元・図の編集を含みます。オフラインで図の種類とLvを変更できます。"
                      : "HTMLには上の共有プレビューの内容だけを収録します。"}
                  </p>
                </>
              ) : (
                <>
                  <p>共有 JSON・HTML は構成図の表示範囲から作成します。</p>
                  <button onClick={() => view(0)}>
                    構成図で共有範囲を確認
                  </button>
                </>
              )}
            </section>
          </details>
        )}
      </nav>
      <div className="analysis-notices" role="region" aria-label="通知">
        {job && (
          <AnalysisNotice key={job.job} label="解析完了" status={job.status}>
            {job.status === "running"
              ? job.stage
              : job.status === "completed"
                ? "解析完了"
                : job.status === "cancelled"
                  ? "中断済み"
                  : "解析失敗"}
            {job.run &&
              h.runs.some((r) => r.id === job.run) &&
              " " + runLabel(job.run)}
            {job.run &&
              job.run !== id &&
              h.runs.some((r) => r.id === job.run) && (
                <button disabled={saving} onClick={() => setId(job.run!)}>
                  結果を表示
                </button>
              )}
            　解析 {job.analysed} 件 ・ 再利用 {job.reused} 件{" "}
            {!!job.file_hits &&
              "・式または接続情報を再利用 " + job.file_hits + " ファイル"}
            {job.status === "running" && (
              <button
                disabled={job.cancelled}
                onClick={() => cancel().catch((e) => alert(String(e)))}
              >
                {job.cancelled ? "中断要求済み" : "中断"}
              </button>
            )}
            {job.status === "cancelled" &&
              (job.resumable ? (
                <button
                  disabled={analysisBlocked || saving}
                  onClick={() => run(undefined, job.job)}
                >
                  再開
                </button>
              ) : (
                "解析条件・接続先を確認して再実行してください"
              ))}
          </AnalysisNotice>
        )}
        {checking && <p role="status">解析状況を確認中…</p>}
        {monitorError && (
          <p role="alert">
            {monitorError}
            <button disabled={busy || checking || saving} onClick={reconnect}>
              状態を再取得
            </button>
          </p>
        )}
        {!!id &&
          !raw &&
          (loadFailure?.id === id ? (
            <p role="alert">
              解析履歴 {runLabel(id)} を読み込めません。{loadFailure.message}
              <button onClick={() => reloadGraph((n) => n + 1)}>
                履歴を再取得
              </button>
            </p>
          ) : (
            <p role="status">解析履歴 {runLabel(id)} を読み込み中…</p>
          ))}
        {error && <p role="alert">{error}</p>}
        {g?.metadata?.partial && (
          <AnalysisNotice key={"partial:" + id} label="部分解析">
            部分解析です。読み取れなかった構成があるため、図にないリソースの削除や不在は判断できません。
          </AnalysisNotice>
        )}
        {g && editor.status}
        {invalidAI && (
          <div role="alert" className="usage">
            {invalidAI.scope ||
              "AI の設定に不足があるため、補助解析を行いませんでした。"}
            「AWS・AI 設定」を確認してください。
          </div>
        )}
        {!!failedTargets?.length && (
          <div role="alert" className="usage">
            AWS の取得に失敗した対象が {failedTargets.length} 件あります。
            {failedTargets.map((item, i) => (
              <div key={i}>{item.scope}</div>
            ))}
          </div>
        )}
        {g?.ai_usage && (
          <AnalysisNotice
            key={"ai:" + id}
            label="AI利用状況"
            warning={!!(skippedCodex || skippedApi)}
          >
            {skippedCodex && (
              <strong>
                静的解析は完了しました。Codexの結果は反映されていません。
                {(
                  {
                    MissingCLI: "Codex CLI のインストールを確認してください。",
                    LoginRequired: "ChatGPT のログインを確認してください。",
                    TimeoutError:
                      "タイムアウトしました。設定で制限時間を延ばしてください。",
                    CLIExecutionFailed:
                      "CLI が異常終了しました。モデル設定と接続を確認してください。",
                    InvalidCLIResponse: "CLI の出力を確認できませんでした。",
                    JSONDecodeError: "CLI の応答を読み取れませんでした。",
                  } as Record<string, string>
                )[skippedCodex.scope || ""] || "診断を確認してください。"}{" "}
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
            　
            {g.ai_usage.models?.length
              ? g.ai_usage.models.map((m) => m.model).join(" → ")
              : g.ai_usage.model}{" "}
            ・ {g.ai_usage.provider === "codex" ? "CLI" : "API"}{" "}
            {g.ai_usage.api_attempts} 回 ・ 推定 {g.inferred?.length || 0} 件　
            {usageText(g.ai_usage)}{" "}
            {skippedApi && (
              <strong>
                補助解析を停止しました。
                {skippedApi.scope || "診断を確認してください。"}
              </strong>
            )}
            {g.ai_usage.models && <ModelUsage models={g.ai_usage.models} />}
          </AnalysisNotice>
        )}
      </div>
      {!snapshot && h.active_aws && (
        <section
          className="usage active-aws"
          aria-label="通常の解析の AWS 照合先"
        >
          <b>次回の AWS 照合先</b>
          <span>
            {h.active_aws.account} ・ {h.active_aws.region} ・{" "}
            {h.active_aws.profile}
          </span>
          <small>
            API 上限 {h.active_aws.limit} 回{" "}
            {h.active_aws.cache_minutes > 0
              ? "・一覧を最大 " + h.active_aws.cache_minutes + " 分再利用"
              : ""}
            {" ・ 照合前に認証を確認。SSO 期限切れ時はブラウザーで承認"}
          </small>
          <button
            disabled={analysisBlocked || saving || !h.repo}
            title="AWS 取得と AI 解析を今回だけ省略します"
            onClick={() => runLocal()}
          >
            今回だけローカル解析
          </button>
        </section>
      )}
      {!id ? (
        <article>
          <small>ARCHSCOPE</small>
          <h1>{h.repo} の構成を確認</h1>
          <p>
            登録したソースと構成ファイルを読み取ります。
            <br />
            {h.active_aws && "保存した主対象の AWS 構成と照合します。"}
            {h.active_provider && h.active_provider !== "mock"
              ? providers[h.active_provider] +
                " で匿名化した候補を補助解析します。"
              : !h.active_aws && "AWS や AI への送信はありません。"}
          </p>
          <button
            className="primary"
            onClick={() => run()}
            disabled={analysisBlocked || !h.repo}
          >
            {busy ? "解析中…" : "最初の解析を開始 →"}
          </button>
        </article>
      ) : (
        g && (
          <>
            {g.investigation && (
              <InvestigationHistory
                key={id}
                data={g.investigation}
                label={resourceLabel}
              />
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
                    "ソース解析",
                  ][tab]
                }
              </h2>
              {tab === 0 && mode === 2 && !snapshot && targetGraph?.network && (
                <NetworkPanel graph={targetGraph} />
              )}
              {tab === 3 ? (
                <span>
                  プロジェクト全体 ・ {snapshot ? "保存時の記録" : runLabel(id)}
                </span>
              ) : tab === 6 ? (
                <span>全リポジトリ</span>
              ) : (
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
              )}
              {tab === 0 &&
                (mode === 3 || mode === 4) &&
                application &&
                !snapshot && (
                  <button
                    onClick={() => {
                      source.change({
                        ...emptySource,
                        diagram: source.cursor.diagram,
                      });
                      view(6);
                    }}
                  >
                    呼び出し経路を確認（{application.flows.length} 件）
                  </button>
                )}
              {tab < 2 && repos.length > 0 && (
                <select
                  aria-label="リポジトリ"
                  value={repository}
                  onChange={(e) => {
                    const v = e.target.value;
                    filterRepo(v);
                    if (
                      stack &&
                      v &&
                      stackRepositories.get(stack.split("/")[0]) !== v
                    )
                      pickStack("");
                    setFocusFilter(noFilter);
                    setHide(noFilter);
                    setListFilter((current) => ({
                      ...noFilter,
                      query: current.query,
                    }));
                    pick("");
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
              {tab !== 6 && tab !== 3 && g.targets && (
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
                    switchDiagram(Number(e.target.value));
                  }}
                >
                  {names.map((name, i) => (
                    <option key={i} value={i}>
                      {name}
                    </option>
                  ))}
                </select>
              )}
              {tab === 0 && mode <= 1 && (
                <>
                  <select
                    aria-label="構成図の詳細度"
                    value={depth}
                    onChange={(e) => {
                      setDepth(+e.target.value);
                      pick("");
                    }}
                  >
                    {(shared ? sharedLevels : levels).map((name, i) => (
                      <option key={i} value={i + 1}>
                        Lv.{i + 1} {name}
                      </option>
                    ))}
                  </select>
                  <small>
                    {nodes.length} 表示 ／ {diagramCandidates.length} 件
                    {placement
                      ? " ・ 配置と主要経路"
                      : depth === 1
                        ? " ・ ? 条件未確定"
                        : ""}
                  </small>
                </>
              )}
              {tab === 0 && !shared && hasTF && (
                <label title="個別に解決できた接続だけを表示。添字は表示順です。">
                  <input
                    type="checkbox"
                    checked={expandTF}
                    onChange={(e) => {
                      setExpandTF(e.target.checked);
                      setFocusFilter(noFilter);
                      setHide(noFilter);
                      pick("");
                      setDepth(4);
                    }}
                  />
                  TF 個別展開
                </label>
              )}
              {!!g.unmappedEdges && (
                <small>対応不明の接続 {g.unmappedEdges} 件を省略</small>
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
                  {hasChildren && (
                    <label>
                      <input
                        type="checkbox"
                        disabled={depth <= 2}
                        checked={stacks}
                        onChange={(e) => groupStacks(e.target.checked)}
                      />
                      スタック枠
                    </label>
                  )}
                  {(hasChildren || stackChoices.length > 1 || !!stack) && (
                    <select
                      aria-label="スタックを絞り込み"
                      title={stackLabels.get(stack) || "全スタック"}
                      value={stack}
                      onChange={(e) => {
                        pickStack(e.target.value);
                        pick("");
                      }}
                    >
                      <option value="">全スタック</option>
                      {stackChoices.map(([id, label]) => (
                        <option key={id} value={id}>
                          {label}
                        </option>
                      ))}
                    </select>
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
                editor.tools(subset || g, lines, selectedCards, () => pick(""))}
              {diagram &&
                h.server_edits &&
                !snapshot &&
                !shared &&
                id > 0 &&
                !filtered?.summary &&
                depth > 1 && (
                  <DiagramWorkspace
                    documents={documents}
                    level={level}
                    key={JSON.stringify([
                      editScope,
                      id,
                      depth,
                      focusFilter,
                      hide,
                      stack,
                      inactive,
                      inferred,
                      dep,
                      nearby,
                      targetIndex,
                    ])}
                    {...diagramChoice}
                    project={h.repo}
                    run={id}
                    graph={g}
                    options={options}
                    instances={instanceView}
                    ready={editor.synced && !busy && !saving}
                    initial={selectedCards}
                    mcp={!!h.mcp_enabled}
                    render={(scene, ids, choose) => (
                      <Diagram
                        mode={mode}
                        placement={scene.placement}
                        depth={scene.depth}
                        graph={scene.graph}
                        rendered={scene.layout}
                        editor={{ ...editor, ready: false }}
                        selected={ids[0] ?? ""}
                        selectedCards={ids}
                        select={choose}
                        lines={scene.lines}
                      />
                    )}
                  />
                )}
              {tab === 0 && (
                <DiagramVisibility
                  stackLabels={stackLabels}
                  sort={listSort}
                  nodes={diagramCandidates}
                  filter={hide}
                  change={setHide}
                />
              )}
              {tab === 1 && (
                <ResourceTools
                  stackLabels={stackLabels}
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
                    {historyOptions}
                  </select>
                </label>
              )}
            </div>
            {diagram && (filterCount(hide) > 0 || filtering) && (
              <div className="resource-tools diagram-conditions">
                {filterCount(hide) > 0 && (
                  <HiddenCards
                    nodes={diagramCandidates}
                    filter={hide}
                    change={setHide}
                    count={diagramCandidates.length - nodes.length}
                  />
                )}
                {filtering && (
                  <>
                    <button onClick={() => setFocusFilter(noFilter)}>
                      対象表示を終了
                    </button>
                    <label>
                      <input
                        type="checkbox"
                        checked={nearby}
                        onChange={(e) => includeNearby(e.target.checked)}
                      />
                      直接の接続先も表示
                    </label>
                  </>
                )}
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
                  !editor.available ? (
                    <p role="status">
                      {editor.loading
                        ? "保存済みの編集を確認しています。"
                        : "保存済みの編集を確認してから図を開いてください。"}
                    </p>
                  ) : nodes.length === 0 && !hasBoundaries && !beforeHide ? (
                    <p role="status">
                      {filtering
                        ? "この図に対象のカードがありません。「対象表示を終了」で戻せます。"
                        : placement
                          ? "主要なリソースがありません。設定は Lv.4 全リソースで確認できます。"
                          : mode === 9
                            ? "AWS 照合で設定変更または指定IDなしとなったリソースがありません。"
                            : "該当するリソースがありません。構成図の種類やリポジトリを変更してください。"}
                    </p>
                  ) : (
                    <Diagram
                      mode={mode}
                      key={editScope + depth}
                      placement={filtered?.summary ? undefined : placement}
                      depth={depth}
                      graph={subset || g}
                      beforeHide={beforeHide}
                      editor={editor}
                      selected={n?.id ?? ""}
                      selectedCards={selectedCards}
                      clearSelection={
                        collapsibleDetails && n ? () => pick("") : undefined
                      }
                      select={pickCard}
                      lines={lines}
                    />
                  )
                ) : (
                  <ResourceTable
                    stackLabels={stackLabels}
                    nodes={nodes}
                    rows={rows}
                    sort={listSort}
                    onSort={(next) => {
                      // A fallback row in the list must not select a diagram card.
                      selectRow(sel);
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
                      {diagram && (
                        <p>
                          <HideSelection
                            ids={selectedCards}
                            filter={hide}
                            change={setHide}
                          />
                        </p>
                      )}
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
                            setHide(noFilter);
                            pick(key);
                            if (Object.keys(edited?.nodes || {}).length > 250) {
                              includeNearby(false);
                              setFocusFilter({ ...noFilter, ids: [key] });
                            }
                          }}
                        >
                          {edited?.nodes[key].logical_id} ・{" "}
                          {edited?.nodes[key].type.split("::").pop()} →<br />
                          <small>{edited?.nodes[key].source.template}</small>
                        </button>
                      ))}
                      {(members?.length || 0) > 250 && (
                        <p>
                          先頭250件を表示中です。ほかの項目はリソース一覧から開けます。
                        </p>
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
                      {!snapshot &&
                        !n.tf_block &&
                        g.nodes[sel] &&
                        n.id === sel && (
                          <details
                            key={JSON.stringify([id, sel, n.annotation])}
                            className="editor"
                          >
                            <summary>表示名・コメントを編集</summary>
                            <form
                              onSubmit={async (e) => {
                                e.preventDefault();
                                if (saving || busy) return;
                                setSaving(true);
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
                                            [sel]: {
                                              ...prev.nodes[sel],
                                              annotation,
                                            },
                                          },
                                        }
                                      : prev,
                                  );
                                  // The server trims both fields. An unchanged response
                                  // does not remount the uncontrolled form.
                                  const label =
                                    form.elements.namedItem("label");
                                  const note = form.elements.namedItem("note");
                                  if (label instanceof HTMLInputElement)
                                    label.value = annotation.label;
                                  if (note instanceof HTMLTextAreaElement)
                                    note.value = annotation.note;
                                  form
                                    .closest("details")
                                    ?.removeAttribute("open");
                                } catch (err) {
                                  alert(String(err));
                                } finally {
                                  setSaving(false);
                                }
                              }}
                            >
                              <label>
                                表示名
                                <input
                                  name="label"
                                  disabled={saving || busy}
                                  maxLength={80}
                                  defaultValue={n.annotation?.label}
                                />
                              </label>
                              <label>
                                コメント
                                <textarea
                                  name="note"
                                  disabled={saving || busy}
                                  rows={3}
                                  maxLength={1000}
                                  defaultValue={n.annotation?.note}
                                />
                              </label>
                              <p>
                                全履歴と再解析後に反映されます。空欄で元に戻せます。
                              </p>
                              <button disabled={saving || busy}>保存</button>
                            </form>
                          </details>
                        )}
                      {!n.type.startsWith("Summary::") && <p>{n.type}</p>}
                      {n.tf_block && <p>Terraform の個別リソース（表示順）</p>}
                      {n.schedule_state && (
                        <p>
                          スケジュール　
                          {(
                            { ENABLED: "有効", DISABLED: "無効" } as Record<
                              string,
                              string
                            >
                          )[n.schedule_state] || "不明"}
                        </p>
                      )}
                      {n.repository &&
                      g.metadata?.repository_roles?.[n.repository]?.length ? (
                        <p>
                          リポジトリの推定用途　
                          {g.metadata.repository_roles[n.repository]
                            .map((r) => roleNames[r] || r)
                            .join("・")}
                        </p>
                      ) : null}
                      {tab === 1 && sourceSite?.node === n.id && (
                        <p>
                          ソース解析の参照箇所　
                          <code>{sourceLocation(sourceSite)}</code>
                        </p>
                      )}
                      {hasFlow && !snapshot && (
                        <button
                          className="rel"
                          onClick={() => {
                            source.change({
                              ...emptySource,
                              diagram: source.cursor.diagram,
                              target: n.id,
                            });
                            view(6);
                          }}
                        >
                          関連する処理フローを見る →
                        </button>
                      )}
                      {n.schedule_expression && (
                        <p>
                          実行条件　<code>{n.schedule_expression}</code>
                        </p>
                      )}
                      {n.framework && <p>フレームワーク　{n.framework}</p>}
                      {n.instance_count !== undefined && (
                        <p>静的なインスタンス数　{n.instance_count}</p>
                      )}
                      {n.stack_id && stackLabels.has(n.stack_id) && (
                        <p title={"内部 ID " + n.stack_id}>
                          スタック　{stackLabels.get(n.stack_id)} ・{" "}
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
                        (Object.hasOwn(g.nodes, n.id) ||
                          Object.hasOwn(editor.data.external ?? {}, n.id)) && (
                          <ConnectionExplorer
                            stackLabels={stackLabels}
                            graph={g}
                            root={n.id}
                            edit={editor.data}
                            sharedLinks={snapshot?.sharedLinks}
                            sort={listSort}
                            render={(
                              { subset, lines, beforeHide },
                              layout,
                              ids,
                              select,
                              connection,
                            ) => (
                              <Diagram
                                connection={connection}
                                graph={subset}
                                beforeHide={beforeHide}
                                lines={lines}
                                mode={0}
                                depth={4}
                                rendered={layout}
                                editor={{
                                  ...editor,
                                  ready: false,
                                  pins: clear.pins,
                                }}
                                selected={ids[0] ?? ""}
                                selectedCards={ids}
                                select={select}
                              />
                            )}
                          />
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
                      {!snapshot && state && n.id === sel && (
                        <AwsResource graph={g} row={state} target={current} />
                      )}
                      {g.inferred?.map((op, index) =>
                        op.from === n.id || op.to === n.id ? (
                          <ReviewCard
                            key={index}
                            rows={g.inferred!}
                            index={index}
                            readOnly={!!snapshot}
                            label={resourceLabel}
                            saving={saving || busy}
                            review={review}
                          />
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
                              onClick={() => openResource(item.id)}
                            >
                              {item.annotation?.label || item.logical_id} ・{" "}
                              {item.type.split("::").pop()}
                              <br />
                              <small>Lv.4 で表示 →</small>
                            </button>
                          ))}
                        </details>
                      )}
                      {g.edges
                        .filter(
                          (e) =>
                            e.evidence_sites?.length &&
                            (e.source_id === n.id || e.target_id === n.id),
                        )
                        .map((edge, i) => (
                          <details
                            key={i}
                            open
                            className="integration-evidence"
                          >
                            <summary>
                              {(
                                {
                                  APP_DEPLOYMENT: "配置候補",
                                  APP_ENV: "環境変数の候補",
                                  APP_DATABASE: "DB 接続候補",
                                  APP_HTTP: "HTTP 接続候補",
                                  APP_WRAPPER: "呼び出し候補",
                                  APP_REQUEST: "HTTP リクエスト候補",
                                  APP_ROUTE: "API 転送候補",
                                  APP_STORAGE: "データ操作候補",
                                  APP_SDK: "AWS SDK 操作候補",
                                  APP_CALL: "処理の呼び出し候補",
                                } as Record<string, string>
                              )[edge.kind] || "候補"}
                              の根拠
                            </summary>
                            {edge.evidence_sites!.map((site, j) => (
                              <button
                                key={j}
                                className="rel"
                                disabled={!g.nodes[site.node]}
                                onClick={() => openResource(site.node)}
                              >
                                <small>
                                  {j === 0
                                    ? "参照元"
                                    : j === edge.evidence_sites!.length - 1
                                      ? "参照先"
                                      : "経由"}
                                </small>
                                <br />
                                {site.template}
                                {site.line ? ":" + site.line : ""}
                              </button>
                            ))}
                          </details>
                        ))}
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
                        <button onClick={() => openResource(n.id)}>
                          構成図で確認 →
                        </button>
                      )}
                    </>
                  )}
                </aside>
              </main>
            ) : tab === 3 ? (
              <DiagnosticPanel
                key={diagnosticCursor.key}
                cursor={diagnosticCursor}
                id={id}
                runs={h.runs}
                graph={raw!}
                offline={!!snapshot}
                aws={hasAWS}
                ai={hasAI}
                go={(kind, target) => {
                  if (kind === 4 && target) {
                    const pos = raw?.targets?.findIndex(
                      (t) => t.account + "/" + t.region === target,
                    );
                    if (pos != null && pos >= 0) choose(pos);
                  }
                  view(kind);
                }}
                locate={openResource}
                details={(node) => {
                  if (repository && g.nodes[node]?.repository !== repository)
                    filterRepo("");
                  setListFilter({ ...noFilter, ids: [node] });
                  setSourceSite(undefined);
                  selectRow(node);
                  view(1);
                }}
                settings={() => configure(true)}
                investigate={(node) => {
                  focusDiagnostic({ node, label: resourceLabel(node) });
                  configure(true);
                }}
                disabled={analysisBlocked || saving}
              />
            ) : tab === 6 ? (
              <SourcePanel
                key={id}
                graph={g}
                {...source}
                locate={openResource}
                open={openSource}
                review={() => view(5)}
              />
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
                    <ReviewList
                      key={id}
                      rows={g.inferred}
                      readOnly={!!snapshot}
                      label={resourceLabel}
                      saving={saving || busy}
                      review={review}
                      openResource={openResource}
                    />
                  ) : (
                    "この解析結果にAIの推定はありません。"
                  )
                ) : tab === 4 ? (
                  g.comparison ? (
                    <>
                      {!snapshot && (
                        <AwsDifference
                          graph={g}
                          target={current}
                          openResource={openResource}
                        />
                      )}
                      <h2>
                        {g.inventory
                          ? "取得したAWS構成との比較"
                          : "保存済みスナップショットとの比較"}
                      </h2>
                      <p>
                        設定変更 {comparisonCounts(g.comparison).changed}{" "}
                        件　・　薄い橙色のノードは設定変更を示します。
                      </p>
                      {g.comparison.map((x) => (
                        <button
                          key={x.node}
                          className="rel"
                          onClick={() => openResource(x.node)}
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
                    "この解析結果に AWS の取得・照合結果はありません。"
                  )
                ) : (
                  <RunDiff key={id + "/" + base} base={base} run={id} />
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
            {tab !== 6 && tab !== 3 && (
              <footer>
                青は通信、緑はデータ操作、橙は送信、紫はイベント、灰は構成上の関係です。通信実績は未確認です。
              </footer>
            )}
          </>
        )
      )}
    </RunLabels.Provider>
  );
}
const root = document.getElementById("root")!;
createRoot(root).render(root.dataset.launcher === "1" ? <Projects /> : <App />);
