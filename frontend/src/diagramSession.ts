import type { DiagramVersion } from "./DiagramWorkspace";
import type { DiagramOp } from "./diagramProposal";
import type { Link } from "./model";
import type { previewOperations, Scene } from "./diagramScene";
import type { request } from "./settings";

type Ticket = {
  share_id: string;
  token: string;
  expires_in: number;
};
type Reply = {
  status: "shared" | "ready" | "pending" | "submitted";
  expires_in: number;
  agent_disconnected?: boolean;
  proposal_id?: string;
  ops?: DiagramOp[];
};
export type Submission = {
  share_id: string;
  stamp: string;
  proposal_id: string;
};

function category(type: string) {
  if (/^(?:Manual::Group|Group::)/.test(type)) return "group";
  if (/::(?:Lambda|EC2|ECS|EKS)::/.test(type)) return "compute";
  if (/::(?:RDS|S3|DynamoDB|ElastiCache)::|::DB$/.test(type)) return "data";
  if (/::(?:SQS|SNS|Events)::/.test(type)) return "queue";
  if (
    /::(?:ApiGateway(?:V2)?|ElasticLoadBalancing(?:V2)?|Network)::/.test(type)
  )
    return "network";
  return type.startsWith("AWS::") ? "service" : "other";
}

function status(link: Link) {
  const parts = link.parts?.length ? link.parts : [link];
  if (parts.some((p) => p.inferred)) return "inferred";
  if (parts.some((p) => p.conditional)) return "conditional";
  if (
    parts.some(
      (p) => (!p.evidence && !p.src && !p.sourceLocation) || p.label === "手動",
    )
  )
    return "unresolved";
  return "confirmed";
}
function rect(scene: Scene, id: string) {
  const { x, y } = scene.layout.pos[id];
  return { id, x, y, width: 200, height: 86 };
}

// Only the local bridge sees these IDs. Annotations, titles and roles must
// never be copied into a share, even from the selected diagram.
export function shareScope(before: Scene, ids: string[]) {
  const selected = new Set(ids);
  const edges = before.lines
    .filter((l) => selected.has(l.a) && selected.has(l.b))
    .map((l) => ({ source: l.a, target: l.b, status: status(l) }));
  const pins = before.edit.levels?.["2"] ?? {};
  const nodes = ids.map((id) => ({
    ...rect(before, id),
    fixed: Object.hasOwn(pins, id),
    kind: category(before.graph.nodes[id].type),
  }));
  return {
    nodes,
    edges,
    omitted: Object.keys(before.layout.pos).length - ids.length,
    unresolved: edges.filter((e) => e.status === "unresolved").length,
  };
}

export type ShareState = {
  ticket?: Ticket;
  reply?: Reply;
  discarding?: boolean;
};

export type Preview = Awaited<ReturnType<typeof previewOperations>>;
export type Receive = (
  ops: DiagramOp[],
  grant?: Submission,
  measured?: Preview,
) => void;
type Input = {
  send: typeof request;
  version: DiagramVersion;
  scope: ReturnType<typeof shareScope>;
  includeDiagnostics?: boolean;
  before: Scene;
  preview: (ops: DiagramOp[]) => Promise<Preview>;
  update: (state?: ShareState, message?: string) => void;
  receive: Receive;
};

// One lifetime per explicit share. Even if the page is restored from the
// back-forward cache, an ended session can only revoke its own late ticket.
export function startSharing({
  send,
  version,
  scope,
  includeDiagnostics = false,
  before,
  preview,
  update,
  receive,
}: Input) {
  const stamp = crypto.randomUUID();
  let ended = false;
  let ticket: Ticket | undefined;
  let submitted: string | undefined;
  let measured: { id?: string; result: Preview } | undefined;
  let discarding = false;
  let cycle = 0;
  let next: ReturnType<typeof setTimeout> | undefined;
  let timeout: ReturnType<typeof setTimeout> | undefined;
  const disconnected =
    "共有を終了しました。期限または接続を確認してください。手動で調整できます。";

  function revoke({ share_id }: Ticket) {
    void send("mcp/revoke", "POST", { share_id }).catch(() => undefined);
  }

  function clearProposal() {
    if (submitted) receive([]);
    submitted = undefined;
    measured = undefined;
  }

  function stop(message = "共有を解除しました。手動で調整できます。") {
    if (ended) return;
    ended = true;
    clearTimeout(next);
    clearTimeout(timeout);
    clearProposal();
    update(undefined, message);
    if (ticket) revoke(ticket);
  }

  // The bridge timestamps a poll before the response reaches the browser.
  // A delayed response must not buy another ten seconds or outlive the grant.
  function heartbeat(started: number, expiresIn = 10) {
    clearTimeout(timeout);
    const left =
      Math.min(10, expiresIn) * 1000 - Math.max(0, Date.now() - started);
    if (left <= 0) {
      stop(disconnected);
      return false;
    }
    timeout = setTimeout(() => stop(disconnected), left);
    return true;
  }

  async function poll(active: Ticket) {
    if (ended || discarding) return;
    const round = cycle;
    const { share_id } = active;
    try {
      let started = Date.now();
      let reply = await send<Reply>("mcp/poll", "POST", { share_id, stamp });
      if (ended || round !== cycle || !heartbeat(started, reply.expires_in))
        return;
      if (reply.status === "pending" && reply.ops) {
        let reason: string | undefined;
        let scene = before;
        try {
          const result = await preview(reply.ops);
          measured = { id: reply.proposal_id, result };
          scene = result.scene;
          if (scene.metrics.crossings === null) reason = "unavailable";
        } catch (e) {
          reason = /固定|選択外|対象外/.test(String(e))
            ? "protected"
            : "conflict";
        }
        if (ended || round !== cycle) return;
        started = Date.now();
        reply = await send<Reply>("mcp/render", "POST", {
          share_id,
          stamp,
          proposal_id: reply.proposal_id,
          nodes: scope.nodes.map(({ id }) => rect(scene, id)),
          overlaps: scene.metrics.overlaps,
          crossings: scene.metrics.crossings ?? 0,
          blocked: reason ? 1 : 0,
          reason,
          omitted: scope.omitted,
        });
        if (ended || round !== cycle || !heartbeat(started, reply.expires_in))
          return;
      }
      // The bridge keeps a submitted proposal available for approval after
      // disconnect, but revokes its bearer token and will not accept new drafts.
      if (reply.agent_disconnected) {
        active = { ...active, token: "" };
        ticket = active;
      }
      update({ ticket: active, reply });
      if (
        reply.status === "submitted" &&
        reply.proposal_id &&
        reply.ops &&
        submitted !== reply.proposal_id
      ) {
        submitted = reply.proposal_id;
        // Reuse the actual rendering only for this unchanged, submitted proposal.
        const match =
          measured?.id === submitted &&
          JSON.stringify(measured.result.operations) ===
            JSON.stringify(reply.ops);
        receive(
          reply.ops,
          { share_id, stamp, proposal_id: submitted },
          match ? measured?.result : undefined,
        );
      }
      next = setTimeout(() => void poll(active), 1200);
    } catch {
      if (round === cycle) stop(disconnected);
    }
  }

  async function discard() {
    if (ended || discarding || !ticket || !submitted) return;
    if (!ticket.token)
      return stop("提案を破棄しました。再調整にはもう一度共有してください。");
    discarding = true;
    cycle++;
    clearTimeout(next);
    update({ ticket, discarding: true });
    try {
      const started = Date.now();
      const reply = await send<Reply>("mcp/discard", "POST", {
        share_id: ticket.share_id,
        stamp,
        proposal_id: submitted,
      });
      if (ended || !heartbeat(started, reply.expires_in)) return;
      clearProposal();
      discarding = false;
      update({ ticket, reply });
      void poll(ticket);
    } catch {
      stop(disconnected);
    }
  }

  async function issue() {
    const {
      view_key,
      run_id,
      mode,
      repository,
      instances,
      diagram,
      revision,
      context,
    } = version;
    update({});
    const started = Date.now();
    heartbeat(started);
    try {
      const issued = await send<Ticket>("mcp/share", "POST", {
        context: {
          view_key,
          run_id,
          mode,
          repository,
          instances,
          diagram,
          revision,
          context,
        },
        stamp,
        level: 2,
        aggregated: false,
        ...scope,
        ...(includeDiagnostics === true ? { include_diagnostics: true } : {}),
      });
      if (ended) return revoke(issued);
      ticket = issued;
      if (!heartbeat(started, ticket.expires_in)) return;
      update({ ticket });
      void poll(ticket);
    } catch {
      stop("共有できません。設定と図の版を確認してください。");
    }
  }
  void issue();
  return { stop, discard };
}
