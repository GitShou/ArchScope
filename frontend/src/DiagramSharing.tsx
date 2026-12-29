import { useEffect, useMemo, useRef, useState } from "react";
import { request } from "./settings";
import { mcpLaunch } from "./mcpLaunch";
import type { DiagramVersion } from "./DiagramWorkspace";
import type { DiagramOp } from "./diagramProposal";
import type { Scene } from "./diagramScene";
import {
  shareScope,
  startSharing,
  type ShareState,
  type Preview,
  type Receive,
} from "./diagramSession";

export type SharePhase = "opening" | "active" | "discarding" | "review";
type Props = {
  before: Scene;
  version: DiagramVersion;
  ids: string[];
  preview: (ops: DiagramOp[]) => Promise<Preview>;
  receive: Receive;
  submitted: boolean;
  hasDraft: boolean;
  locked: (state?: SharePhase) => void;
  busy: boolean;
};

function LaunchExample() {
  const [python, choose] = useState(false);
  const [status, show] = useState("");
  const port = typeof location === "undefined" ? "8765" : location.port || "80";
  const command = mcpLaunch(port, python);
  return (
    <details className="mcp-launch">
      <summary>MCP の起動例</summary>
      <label>
        起動環境
        <select
          aria-label="MCP の起動環境"
          value={python ? "python" : "windows"}
          onChange={(e) => {
            choose(e.target.value === "python");
            show("");
          }}
        >
          <option value="windows">Windows ポータブル版</option>
          <option value="python">Python ソース版</option>
        </select>
      </label>
      {python ? (
        <p>ArchScope を導入した Python 環境を指定してください。</p>
      ) : (
        <p>
          展開したフォルダーでの起動例です。MCP クライアントには{" "}
          <code>ArchScope.exe</code> の絶対パスと、下記の <code>--mcp</code>{" "}
          以降の引数を指定してください。フォルダーを移動したらパスも更新してください。
        </p>
      )}
      {command && (
        <>
          <code>{command}</code>
          <button
            type="button"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(command);
                show("起動例をコピーしました。一時キーは含まれません。");
              } catch {
                show("コピーできません。起動例を選択してコピーしてください。");
              }
            }}
          >
            起動例をコピー
          </button>
        </>
      )}
      {status && <p role="status">{status}</p>}
      <p>
        自動では接続しません。共有後の「接続情報」で一時キーを確認できます。
      </p>
    </details>
  );
}

export function DiagramSharing({
  before,
  version,
  ids,
  preview,
  receive,
  submitted,
  hasDraft,
  locked,
  busy,
}: Props) {
  const [sharing, setSharing] = useState<ShareState>();
  const [message, info] = useState("");
  const active = useRef<ReturnType<typeof startSharing> | undefined>(undefined);
  const scope = useMemo(() => shareScope(before, ids), [before, ids]);
  // A different selection, an ended grant or another share needs fresh consent.
  const [consent, setConsent] = useState<typeof scope>();
  const includeDiagnostics = consent === scope;
  const { nodes, edges, omitted, unresolved } = scope;
  const tooMany = nodes.length > 200 || edges.length > 1000;
  const ticket = sharing?.ticket;
  const connection = sharing?.reply;
  const reviewOnly = connection?.agent_disconnected;

  useEffect(() => {
    function stop() {
      active.current?.stop();
    }
    window.addEventListener("pagehide", stop);
    return () => {
      window.removeEventListener("pagehide", stop);
      stop();
    };
  }, [before, ids, version]);

  function share() {
    if (active.current || hasDraft || !ids.length || tooMany || busy) return;
    active.current = startSharing({
      send: request,
      version,
      scope,
      includeDiagnostics,
      before,
      preview,
      receive,
      update(state, text) {
        setSharing(state);
        if (!state) {
          active.current = undefined;
          setConsent(undefined);
        }
        if (!state || !state.ticket) info(text ?? "");
        locked(
          !state
            ? undefined
            : !state.ticket
              ? "opening"
              : state.discarding
                ? "discarding"
                : state.reply?.agent_disconnected
                  ? "review"
                  : "active",
        );
      },
    });
  }

  return (
    <fieldset
      disabled={busy}
      className={sharing ? "workspace-shared" : undefined}
    >
      <legend>エージェントに調整を依頼</legend>
      <LaunchExample />
      <p>
        {sharing ? "共有範囲" : "共有する範囲"}　カード {nodes.length} 件（固定{" "}
        {nodes.filter((n) => n.fixed).length} 件）・範囲内の接続 {edges.length}{" "}
        件（未解決 {unresolved} 件）
        <br />
        選択外のカード {omitted} 件は件数のみ
      </p>
      {!sharing ? (
        <>
          <p>共有せずに、手動で図の調整を続けられます。</p>
          <p>
            選択したカードの分類・位置・接続を仮IDで共有します。図の名前・役割名・注釈は渡しません。接続先が外部に情報を送信する場合があります。
          </p>
          <label>
            <input
              type="checkbox"
              checked={includeDiagnostics}
              disabled={!ids.length || hasDraft || tooMany}
              onChange={(e) => setConsent(e.target.checked ? scope : undefined)}
            />
            今回だけ、選択したカードの診断要約も共有する
          </label>
          <p>
            診断の分類・重要度・件数と、原因を表す定型語だけを共有します。原文・ファイル名・パス・選択外の診断は渡しません。
          </p>
          {tooMany && (
            <p role="alert">
              カード200件、接続1,000件以内に絞り込んでください。
            </p>
          )}
          <button disabled={!ids.length || hasDraft || tooMany} onClick={share}>
            選択範囲を共有
          </button>
        </>
      ) : (
        <>
          <p role="status">
            {!ticket
              ? "共有を準備しています"
              : sharing.discarding
                ? "提案を破棄しています"
                : reviewOnly
                  ? "エージェントは切断済みです。受信した提案を保存するか、破棄して再度共有してください。"
                  : submitted
                    ? "提案を受信しました"
                    : connection?.status === "ready"
                      ? "配置の計測を返しました"
                      : "共有中"}
            {ticket &&
              !sharing.discarding &&
              " ・ 残り " +
                (connection?.expires_in ?? ticket.expires_in) +
                " 秒"}
          </p>
          {ticket && !reviewOnly && includeDiagnostics && (
            <p>選択したカードの診断要約も共有中です。</p>
          )}
          {ticket?.token && (
            <details>
              <summary>接続情報</summary>
              <p>
                選択したクライアントの環境変数 ARCHSCOPE_MCP_TOKEN
                に一時キーを設定します。会話には貼り付けないでください。
              </p>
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
                  const session = active.current;
                  try {
                    await navigator.clipboard.writeText(ticket.token);
                    if (active.current === session)
                      info(
                        "一時キーをコピーしました。設定後はクリップボードから削除してください。",
                      );
                  } catch {
                    if (active.current === session)
                      info(
                        "コピーできません。クリップボードの権限を確認してください。",
                      );
                  }
                }}
              >
                一時キーをコピー
              </button>
            </details>
          )}
          <div className="workspace-actions">
            {submitted && (
              <button
                disabled={sharing.discarding}
                onClick={() => active.current?.discard()}
              >
                {reviewOnly ? "提案を破棄して終了" : "破棄して再調整"}
              </button>
            )}
            {!reviewOnly && (
              <button onClick={() => active.current?.stop()}>共有を解除</button>
            )}
          </div>
        </>
      )}
      {message && !reviewOnly && <p role="status">{message}</p>}
    </fieldset>
  );
}
