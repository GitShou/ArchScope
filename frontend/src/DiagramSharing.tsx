import { useEffect, useRef, useState } from "react";
import { request } from "./settings";
import type { DiagramVersion } from "./DiagramWorkspace";
import type { DiagramOp } from "./diagramProposal";
import type { Graph, Link } from "./model";
import type { ViewOptions } from "./viewModel";
import { previewOperations, type Scene } from "./diagramScene";

type Ticket = {
  share_id: string;
  token: string;
  expires_in: number;
  stamp: string;
};
type Reply = {
  status: "shared" | "ready" | "pending" | "submitted";
  expires_in: number;
  proposal_id?: string;
  ops?: DiagramOp[];
};
export type Submission = {
  share_id: string;
  stamp: string;
  proposal_id: string;
};

type Props = {
  graph: Graph;
  options: ViewOptions;
  before: Scene;
  version: DiagramVersion;
  ids: string[];
  receive: (ops: DiagramOp[], grant?: Submission) => void;
  submitted: boolean;
  hasDraft: boolean;
  locked: (state: boolean) => void;
  discarding: (value: boolean) => void;
  busy: boolean;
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

function revoke(ticket: Ticket) {
  return request("mcp/revoke", "POST", { share_id: ticket.share_id }).catch(
    () => undefined,
  );
}

export function DiagramSharing({
  graph,
  options,
  before,
  version,
  ids,
  receive,
  submitted,
  hasDraft,
  locked,
  discarding,
  busy,
}: Props) {
  const [ticket, setTicket] = useState<Ticket>();
  const [connection, setConnection] = useState<Reply>();
  const [message, info] = useState("");
  const [opening, start] = useState(false);
  const live = useRef(false);
  const active = useRef<Ticket | undefined>(undefined);
  const seen = useRef("");
  const notify = useRef(receive);
  useEffect(() => {
    notify.current = receive;
  }, [receive]);

  useEffect(() => {
    live.current = true;
    function stop() {
      live.current = false;
      setTicket(undefined);
      setConnection(undefined);
      if (seen.current) notify.current([]);
      seen.current = "";
      if (active.current) void revoke(active.current);
      active.current = undefined;
      locked(false);
    }
    function resume() {
      live.current = true;
    }
    window.addEventListener("pageshow", resume);
    window.addEventListener("pagehide", stop);
    return () => {
      window.removeEventListener("pageshow", resume);
      window.removeEventListener("pagehide", stop);
      stop();
    };
  }, [locked]);

  function finish(text: string) {
    if (active.current) void revoke(active.current);
    active.current = undefined;
    setTicket(undefined);
    setConnection(undefined);
    locked(false);
    info(text);
    if (seen.current) notify.current([]);
    seen.current = "";
  }

  async function share() {
    if (opening || hasDraft || !ids.length) return;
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
    if (nodes.length > 200 || edges.length > 1000) {
      info("カード200件、接続1,000件以内に絞り込んでください。");
      return;
    }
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
    const stamp = crypto.randomUUID();
    start(true);
    locked(true);
    info("");
    try {
      const issued = await request<Ticket>("mcp/share", "POST", {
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
        nodes,
        edges,
        omitted: Object.keys(before.layout.pos).length - ids.length,
        unresolved: edges.filter((e) => e.status === "unresolved").length,
      });
      if (!live.current) {
        void revoke(issued);
        return;
      }
      active.current = { ...issued, stamp };
      setTicket(active.current);
    } catch {
      locked(false);
      info("共有できません。設定と図の版を確認してください。");
    } finally {
      start(false);
    }
  }

  useEffect(() => {
    if (!ticket) return;
    let running = true;
    const { share_id, stamp } = ticket;
    let timer: number | undefined;
    async function poll() {
      if (!running || active.current !== ticket) return;
      try {
        let r = await request<Reply>("mcp/poll", "POST", { share_id, stamp });
        if (!running || active.current !== ticket) return;
        if (r.status === "pending" && r.ops) {
          let scene = before,
            reason: string | undefined;
          try {
            const p = await previewOperations(
              graph,
              options,
              before,
              ids,
              r.ops,
            );
            scene = p.scene;
            if (scene.metrics.crossings === null) reason = "unavailable";
          } catch (e) {
            reason = /固定|選択外|対象外/.test(String(e))
              ? "protected"
              : "conflict";
          }
          if (!running || active.current !== ticket) return;
          r = await request<Reply>("mcp/render", "POST", {
            share_id,
            stamp,
            proposal_id: r.proposal_id,
            nodes: ids.map((id) => rect(scene, id)),
            overlaps: scene.metrics.overlaps,
            crossings: scene.metrics.crossings ?? 0,
            blocked: reason ? 1 : 0,
            reason,
            omitted: Object.keys(scene.layout.pos).length - ids.length,
          });
        }
        if (!running || active.current !== ticket) return;
        setConnection(r);
        if (
          r.status === "submitted" &&
          r.proposal_id &&
          r.ops &&
          r.proposal_id !== seen.current
        ) {
          seen.current = r.proposal_id;
          notify.current(r.ops, {
            share_id,
            stamp,
            proposal_id: r.proposal_id,
          });
        }
        timer = window.setTimeout(poll, 1200);
      } catch {
        if (running)
          finish("共有を終了しました。期限または接続を確認してください。");
      }
    }
    void poll();
    return () => {
      running = false;
      window.clearTimeout(timer);
    };
  }, [graph, options, before, ids, ticket, locked]);
  async function discard() {
    if (!ticket || !connection?.proposal_id) return;
    discarding(true);
    try {
      await request("mcp/discard", "POST", {
        share_id: ticket.share_id,
        stamp: ticket.stamp,
        proposal_id: connection.proposal_id,
      });
      if (active.current !== ticket) return;
      notify.current([]);
      setConnection(undefined);
    } catch {
      if (active.current === ticket) finish("共有を終了しました。");
    } finally {
      discarding(false);
    }
  }
  return (
    <fieldset disabled={busy || opening}>
      <legend>エージェントに調整を依頼</legend>
      {!ticket ? (
        <>
          <p>
            選択したカードの分類・位置・接続を仮IDで共有します。接続先が外部に情報を送信する場合があります。
          </p>
          <button disabled={!ids.length || hasDraft} onClick={share}>
            選択範囲を共有
          </button>
        </>
      ) : (
        <>
          <p role="status">
            {submitted
              ? "提案を受信しました"
              : connection?.status === "ready"
                ? "配置の計測を返しました"
                : "共有中"}{" "}
            ・ 残り {connection?.expires_in ?? ticket.expires_in} 秒
          </p>
          <details>
            <summary>接続情報</summary>
            <p>
              選択したクライアントの環境変数 ARCHSCOPE_MCP_TOKEN
              に一時キーを設定します。会話には貼り付けないでください。
            </p>
            <code>python -m archscope.diagram_mcp --port {location.port}</code>
            <label>
              一時キー
              <input
                type="password"
                aria-label="MCP 一時キー"
                readOnly
                value={ticket.token}
                onFocus={(e) => e.target.select()}
              />
            </label>
            <button
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(ticket.token);
                  info(
                    "一時キーをコピーしました。設定後はクリップボードから削除してください。",
                  );
                } catch {
                  info(
                    "コピーできません。クリップボードの権限を確認してください。",
                  );
                }
              }}
            >
              一時キーをコピー
            </button>
          </details>
          <div className="workspace-actions">
            {submitted && <button onClick={discard}>破棄して再調整</button>}
            <button onClick={() => finish("共有を解除しました。")}>
              共有を解除
            </button>
          </div>
        </>
      )}
      {message && <p>{message}</p>}
    </fieldset>
  );
}
