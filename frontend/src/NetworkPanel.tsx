import { useMemo, useRef, useState } from "react";
import type { Graph } from "./model";
import {
  inspectPath,
  matchesPort,
  type Endpoint,
  type Flow,
  type Network,
  type Rule,
} from "./network";
import "./network.css";

const statusText = {
  allow: "許可",
  deny: "拒否",
  unknown: "情報不足",
  configured: "設定あり",
  blocked: "遮断",
};
type Label = (id?: string | null) => string;
type Data = { network: Network; label: Label };

function Status({ value }: { value: keyof typeof statusText }) {
  return (
    <b className="net-status" data-status={value}>
      {statusText[value]}
    </b>
  );
}
function portLabel(rule: Rule) {
  if (rule.protocol === "ALL") return "すべて";
  if (rule.start == null || rule.end == null) return "—";
  return rule.start === rule.end
    ? String(rule.start)
    : rule.start + "–" + rule.end;
}

function EndpointFields({
  network,
  label,
  title,
  endpoint,
  update,
  source,
}: Data & {
  title: string;
  endpoint: Endpoint;
  update: (end: Endpoint) => void;
  source?: boolean;
}) {
  return (
    <fieldset>
      <legend>{title}</legend>
      <label>
        セキュリティグループ
        <select
          aria-label={title + " SG"}
          value={endpoint.group}
          onChange={(e) => update({ ...endpoint, group: e.target.value })}
        >
          <option value="">選択してください</option>
          {Object.keys(network.groups).map((id) => (
            <option key={id} value={id}>
              {label(id)}
            </option>
          ))}
        </select>
      </label>
      <label>
        サブネット
        <select
          aria-label={title + " サブネット"}
          value={endpoint.subnet ?? ""}
          onChange={(e) => update({ ...endpoint, subnet: e.target.value })}
        >
          <option value="">指定なし</option>
          {Object.entries(network.subnets).map(([id, s]) => (
            <option key={id} value={id}>
              {label(id)} {s.cidr}
            </option>
          ))}
        </select>
      </label>
      <div className="net-address">
        <label>
          IP アドレス
          <input
            aria-label={title + " IP"}
            value={endpoint.ip ?? ""}
            maxLength={45}
            autoComplete="off"
            spellCheck={false}
            placeholder="任意"
            onChange={(e) => update({ ...endpoint, ip: e.target.value.trim() })}
          />
        </label>
        <label>
          ポート
          <input
            aria-label={title + " ポート"}
            type="number"
            min={1}
            max={65535}
            placeholder={source ? "任意" : "必須"}
            value={endpoint.port ?? ""}
            onChange={(e) =>
              update({
                ...endpoint,
                port:
                  e.target.value === "" ? undefined : e.target.valueAsNumber,
              })
            }
          />
        </label>
      </div>
    </fieldset>
  );
}

function Inspector({
  network,
  label,
  routesLimited,
}: Data & { routesLimited: boolean }) {
  const [from, setFrom] = useState<Endpoint>({ group: "" });
  const [to, setTo] = useState<Endpoint>({ group: "", port: 443 });
  const [protocol, setProtocol] = useState<Flow["protocol"]>("TCP");
  const result = inspectPath(network, { from, to, protocol }, routesLimited);
  if (!Object.keys(network.groups).length)
    return <p>判定に使えるセキュリティグループがありません。</p>;
  return (
    <>
      <div className="net-row">
        <label>
          プロトコル
          <select
            value={protocol}
            onChange={(e) =>
              setProtocol(e.target.value === "UDP" ? "UDP" : "TCP")
            }
          >
            <option>TCP</option>
            <option>UDP</option>
          </select>
        </label>
        <p>
          両側のサブネットを選ぶと経路と ACL
          も調べます。復路の確認には送信元ポートを指定してください。
        </p>
      </div>
      <div className="net-endpoints">
        <EndpointFields
          network={network}
          label={label}
          title="送信元"
          endpoint={from}
          update={setFrom}
          source
        />
        <EndpointFields
          network={network}
          label={label}
          title="宛先"
          endpoint={to}
          update={setTo}
        />
      </div>
      <div role="status" aria-live="polite" className="net-decision">
        <div>
          {result.scope === "sg" ? "SG のみの判定" : "SG・経路・ACL の判定"}{" "}
          <Status value={result.status} />
        </div>
        <ol>
          {result.checks.map(({ name, status, detail, rule }) => (
            <li key={name}>
              <span>{name}</span>
              <Status value={status} />
              <div>
                {detail}
                {rule && (
                  <small>
                    {label(rule.owner)}{" "}
                    {rule.number != null && "#" + rule.number} ・{" "}
                    {rule.protocol} {portLabel(rule)} ・{" "}
                    {rule.peer ? label(rule.peer) : (rule.cidr ?? "相手不明")}
                    {rule.source !== rule.owner &&
                      " ・ 根拠 " + label(rule.source)}
                  </small>
                )}
              </div>
            </li>
          ))}
        </ol>
      </div>
      <p>
        指定した各 SG を単独で評価します。SG は往路の送受信、異なるサブネットの
        ACL は往復を確認します。IP
        が空欄の場合は既知のサブネット全体で照合します。
      </p>
    </>
  );
}

const PAGE = 60;
function Rows({
  columns,
  rows,
}: {
  columns: string[];
  rows: React.ReactNode[][];
}) {
  const [page, setPage] = useState(0);
  const start = page * PAGE;
  return (
    <>
      <div className="net-row net-pager">
        <b role="status">
          {rows.length
            ? start +
              1 +
              "〜" +
              Math.min(rows.length, start + PAGE) +
              " / " +
              rows.length +
              " 件"
            : "該当する設定はありません"}
        </b>
        {rows.length > PAGE && (
          <>
            <button
              type="button"
              disabled={page === 0}
              onClick={() => setPage(page - 1)}
            >
              前へ
            </button>
            <button
              type="button"
              disabled={start + PAGE >= rows.length}
              onClick={() => setPage(page + 1)}
            >
              次へ
            </button>
          </>
        )}
      </div>
      {!!rows.length && (
        <div className="net-table" key={page}>
          <table>
            <thead>
              <tr>
                {columns.map((name) => (
                  <th key={name} scope="col">
                    {name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.slice(start, start + PAGE).map((cells, i) => (
                <tr key={i}>
                  {cells.map((value, j) => (
                    <td key={j}>{value}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function SettingsTable({ network, label, routes }: Data & { routes: boolean }) {
  const [search, setSearch] = useState("");
  const [kind, chooseKind] = useState("");
  const [protocol, chooseProtocol] = useState("");
  const [port, setPort] = useState("");
  const kinds = routes
    ? [...new Set(network.routes.map((r) => r.kind))].sort()
    : ["SG", "ACL"];
  const terms = search.trim().toLowerCase().split(/\s+/);
  function includes(parts: (string | null | undefined)[]) {
    const line = parts.join(" ").toLowerCase();
    return terms.every((term) => line.includes(term));
  }
  const columns = routes
    ? ["起点", "種別", "宛先 CIDR", "経由先・参照先", "ルートテーブル", "状態"]
    : [
        "種別",
        "適用先",
        "方向",
        "プロトコル",
        "ポート",
        "相手",
        "判定",
        "根拠",
      ];
  const rows = routes
    ? network.routes.flatMap((r) => {
        if (kind && kind !== r.kind) return [];
        const table = r.table
          ? label(r.table) + (r.inherited ? "（継承）" : "")
          : r.inherited
            ? "不明（継承）"
            : "—";
        const row = [
          label(r.source),
          r.kind,
          r.destination ?? "—",
          label(r.target),
          table,
        ];
        if (
          !includes([...row, r.source, r.target, r.table, statusText[r.status]])
        )
          return [];
        return [[...row, <Status key="state" value={r.status} />]];
      })
    : network.rules.flatMap((r) => {
        if (
          (kind && r.kind.toUpperCase() !== kind) ||
          (protocol && r.protocol !== protocol && r.protocol !== "ALL") ||
          (port && !matchesPort(r, Number(port)))
        )
          return [];
        const row = [
          r.kind === "sg" ? "SG" : "ACL #" + (r.number ?? "?"),
          label(r.owner),
          r.direction === "in" ? "受信" : "送信",
          r.protocol,
          portLabel(r),
          r.peer ? label(r.peer) : (r.cidr ?? "不明"),
        ];
        const source = label(r.source);
        if (
          !includes([
            ...row,
            source,
            r.source,
            r.owner,
            r.peer,
            statusText[r.action],
          ])
        )
          return [];
        return [[...row, <Status key="state" value={r.action} />, source]];
      });
  return (
    <>
      <div className="net-row net-filters">
        <label>
          検索
          <input
            type="search"
            value={search}
            placeholder="名前・CIDR・状態"
            onChange={(e) => setSearch(e.target.value)}
          />
        </label>
        <label>
          種別
          <select value={kind} onChange={(e) => chooseKind(e.target.value)}>
            <option value="">すべて</option>
            {kinds.map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
        </label>
        {!routes && (
          <>
            <label>
              プロトコル
              <select
                value={protocol}
                onChange={(e) => chooseProtocol(e.target.value)}
              >
                <option value="">すべて</option>
                {[...new Set(network.rules.map((r) => r.protocol))]
                  .sort()
                  .map((p) => (
                    <option key={p}>{p}</option>
                  ))}
              </select>
            </label>
            <label>
              ポート
              <input
                type="number"
                min="0"
                max="65535"
                value={port}
                placeholder="すべて"
                onChange={(e) => setPort(e.target.value)}
              />
            </label>
          </>
        )}
      </div>
      <p>
        {routes
          ? "継承はメインルートテーブルの適用を示します。DNS や経由先の設定だけでは疎通を確認できません。"
          : "明示されたルールを表示します。ポートのない ICMP などは「—」で示します。プロトコルやポートを指定すると ALL も含みます。"}
      </p>
      <Rows
        key={JSON.stringify([search, kind, protocol, port])}
        columns={columns}
        rows={rows}
      />
    </>
  );
}

function Details({ network, graph }: { network: Network; graph: Graph }) {
  const [tab, select] = useState(
    Object.keys(network.groups).length ? 0 : network.rules.length ? 1 : 2,
  );
  const label = useMemo(() => {
    const names = new Map<string, string>();
    const used = new Set<string>();
    const duplicates = new Set<string>();
    for (const n of Object.values(graph.nodes)) {
      const name = n.annotation?.label || n.logical_id;
      if (used.has(name)) duplicates.add(name);
      names.set(n.id, name);
      used.add(name);
    }
    return (id?: string | null) => {
      if (!id) return "—";
      const name = names.get(id);
      return !name ? id : duplicates.has(name) ? name + " (" + id + ")" : name;
    };
  }, [graph.nodes]);
  return (
    <>
      <div className="net-row net-tabs">
        {["通信判定", "SG・ACL ルール", "経路・DNS"].map((name, i) => (
          <button
            key={i}
            type="button"
            aria-pressed={tab === i}
            onClick={() => select(i)}
          >
            {name}
          </button>
        ))}
      </div>
      <div className="net-body">
        <div hidden={tab !== 0}>
          <Inspector
            network={network}
            label={label}
            routesLimited={graph.diagnostics.some(
              (d) => d.code === "NETWORK_ROUTES_LIMIT",
            )}
          />
        </div>
        {tab !== 0 && (
          <SettingsTable
            key={tab}
            routes={tab === 2}
            network={network}
            label={label}
          />
        )}
      </div>
    </>
  );
}

export function NetworkPanel({ graph }: { graph: Graph }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  if (!graph.network) return null;
  // DNS-only analyses have no policy facts. Conversely, SGs may exist
  // without any route records.
  const network: Network = {
    routes: graph.network.routes ?? [],
    rules: graph.network.rules ?? [],
    groups: graph.network.groups ?? {},
    acls: graph.network.acls ?? {},
    subnets: graph.network.subnets ?? {},
  };
  return (
    <>
      <button
        type="button"
        aria-haspopup="dialog"
        onClick={() => {
          setOpen(true);
          dialog.current?.showModal();
        }}
      >
        通信経路
      </button>
      <dialog
        className="net-panel"
        ref={dialog}
        aria-labelledby="net-title"
        onClose={() => setOpen(false)}
      >
        <div className="net-row net-title">
          <h2 id="net-title">通信経路</h2>
          <p>
            全リポジトリの構成を対象にした静的判定です。実通信や疎通は確認していません。
          </p>
          <button type="button" onClick={() => dialog.current?.close()}>
            閉じる
          </button>
        </div>
        {open && <Details network={network} graph={graph} />}
      </dialog>
    </>
  );
}
