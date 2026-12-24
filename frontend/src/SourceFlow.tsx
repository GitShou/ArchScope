import type { Graph } from "./model";
import {
  sequence,
  stageName,
  stepStatuses,
  sourceLocation,
  type ApiFlow,
  type Call,
  type SourceStep,
} from "./sourceAnalysis";

type Navigate = {
  locate: (id: string) => void;
  graph: Graph;
  open: (step: SourceStep) => void;
};

function Evidence({
  step,
  graph,
  open,
  locate,
  target,
}: Navigate & { step: SourceStep; target?: SourceStep }) {
  const { node } = step;
  const candidates = step.candidates?.filter((id) =>
    Object.hasOwn(graph.nodes, id),
  );
  return (
    <div className="source-step">
      <div className="source-tags">
        <b>{stageName(step.kind)}</b>
        <span data-status={step.status}>{stepStatuses[step.status]}</span>
        {step.branch && <span>分岐　{step.branch}</span>}
      </div>
      <div className="source-step-title">{step.label}</div>
      <div className="source-citation">
        <small>{step.repository}</small>
        {node && Object.hasOwn(graph.nodes, node) ? (
          <button title="リソース一覧で定義元を確認" onClick={() => open(step)}>
            {sourceLocation(step)}
          </button>
        ) : (
          <span>{sourceLocation(step)}</span>
        )}
        {node && Object.hasOwn(graph.nodes, node) && (
          <button
            onClick={() => locate(node)}
            aria-label={step.label + " を構成図で確認"}
          >
            図で確認
          </button>
        )}
      </div>
      {step.reason && <p className="source-note">{step.reason}</p>}
      {target && (
        <div className="source-citation">
          <small data-status={target.status}>
            接続先候補（{stepStatuses[target.status]}）
          </small>
          {target.node && Object.hasOwn(graph.nodes, target.node) ? (
            <button onClick={() => open(target)}>
              {target.repository} ・ {target.label}
            </button>
          ) : (
            <span>
              {target.repository} ・ {target.label}
            </span>
          )}
        </div>
      )}
      {!!candidates?.length && (
        <div className="source-candidates">
          <small>未確定の候補　{candidates.length} 件</small>
          {candidates.map((id) => {
            const item = graph.nodes[id];
            const site = {
              ...step,
              node: id,
              file: item.source.template,
              line: item.source.line ?? 0,
            };
            return (
              <button key={id} onClick={() => open(site)}>
                {item.repository && item.repository + " ・ "}
                {item.logical_id}
                <small>{sourceLocation(site)}</small>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

function Message({
  call,
  calls,
  lane,
}: {
  call: Call;
  calls: Call[];
  lane: number;
}) {
  const center = (actor: number) => (actor + 0.5) * lane;
  const x = center(call.actor);
  const from = call.from === undefined ? undefined : calls[call.from];
  const start = from && center(from.actor);
  const sign = start !== undefined && start > x ? -1 : 1;
  const loop = start === x;
  const y = loop ? 31 : 16;
  return (
    <div
      className="source-message"
      data-status={call.step.status}
      style={{ backgroundSize: lane + "px 100%" }}
    >
      <svg width="100%" height="48" aria-hidden="true">
        {start !== undefined && (
          <>
            <path
              d={
                loop
                  ? "M" + x + " 4h-40v27h34"
                  : "M" + start + " 16H" + (x - sign * 6)
              }
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeDasharray={
                {
                  static: "",
                  conditional: "8 4",
                  inferred: "4 4",
                  unresolved: "2 5",
                }[call.step.status]
              }
            />
            <path
              d={"M" + x + " " + y + " l" + -sign * 10 + " -5v10z"}
              fill="currentColor"
            />
          </>
        )}
        {start === undefined && (
          <circle cx={x} cy={y} r="5" fill="currentColor" />
        )}
        <text
          x={x}
          y="46"
          textAnchor="middle"
          fill="currentColor"
          fontSize="12"
          stroke="var(--panel)"
          strokeWidth="4"
          paintOrder="stroke"
        >
          {call.step.branch || stageName(call.step.kind)}
        </text>
      </svg>
    </div>
  );
}

export function SourceFlow({
  flow,
  diagram,
  graph,
  open,
  locate,
}: Navigate & { flow: ApiFlow; diagram: boolean }) {
  const { calls, actors, evidence } = sequence(flow.steps);
  const lane = Math.max(
    92,
    Math.min(144, Math.floor(740 / Math.max(1, actors.length))),
  );
  const lanes = {
    gridTemplateColumns: "minmax(265px,1fr) " + lane * actors.length + "px",
    minWidth: 265 + lane * actors.length,
  };
  return (
    <>
      {flow.reason && <p className="source-note">{flow.reason}</p>}
      {calls.length > 0 ? (
        <>
          <p>
            条件付きは静的解析で見つけた接続候補です。実行時の到達や順序は未確認です。
          </p>
          <div
            className={
              diagram ? "source-sequence source-scroll" : "source-path"
            }
            aria-label={diagram ? "シーケンス図" : "処理フロー"}
            role="region"
          >
            {diagram && (
              <div className="source-actors" style={lanes}>
                <b>処理・定義元</b>
                <div>
                  {actors.map(({ name, repository }, i) => (
                    <div key={i} style={{ width: lane }}>
                      <b>{name}</b>
                      <small>{repository}</small>
                    </div>
                  ))}
                </div>
              </div>
            )}
            <ol>
              {calls.map((call, i) => (
                <li
                  key={i}
                  style={diagram ? lanes : undefined}
                  data-branch={!!call.step.branch}
                  data-connected={call.from === i - 1}
                >
                  <div className="source-call">
                    <div className="source-index">
                      {call.from !== undefined && (
                        <small>{call.from + 1} から</small>
                      )}
                      <span>{i + 1}</span>
                    </div>
                    <Evidence
                      step={call.step}
                      graph={graph}
                      open={open}
                      locate={locate}
                      target={call.target}
                    />
                  </div>
                  {diagram && <Message call={call} calls={calls} lane={lane} />}
                </li>
              ))}
            </ol>
          </div>
        </>
      ) : (
        <p>実装側の処理順を特定できませんでした。</p>
      )}
      {!!evidence.length && (
        <div className="source-evidence">
          <h3>仕様・配置の根拠</h3>
          {evidence.map((step, i) => (
            <Evidence
              key={i}
              step={step}
              graph={graph}
              open={open}
              locate={locate}
            />
          ))}
        </div>
      )}
    </>
  );
}
