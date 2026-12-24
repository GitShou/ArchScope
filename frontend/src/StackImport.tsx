import { useEffect, useState, useRef } from "react";
import type { Inputs, Schema } from "./cloudformation";
import { request, stackConnections } from "./settings";

type Preview = Required<Inputs[string]> & { skipped: number };
type Page = { stacks: string[]; token?: string };
type Connections = Awaited<ReturnType<typeof stackConnections>>;

export function StackImport({
  schema,
  runId,
  pending,
  current,
  apply,
}: {
  schema: Schema;
  runId: number;
  pending: (value: boolean) => void;
  current: Inputs;
  apply: (id: string, value: Inputs[string]) => void;
}) {
  const roots = Object.keys(schema);
  const [root, setRoot] = useState(roots[0]);
  const [options, setOptions] = useState<Connections>([]);
  const [target, setTarget] = useState({
    account: "",
    profile: "",
    region: "",
  });
  const [stack, setStack] = useState("");
  const [page, setPage] = useState<Page>();
  const [preview, show] = useState<Preview>();
  const result = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (preview) result.current?.scrollIntoView({ block: "center" });
  }, [preview]);
  const [busy, wait] = useState<"init" | "list" | "more" | "inputs" | false>(
    "init",
  );
  useEffect(() => {
    pending(!!preview || busy === "inputs");
  }, [preview, busy, pending]);
  const [error, warn] = useState("");
  const [message, notify] = useState("");
  useEffect(() => {
    let live = true;
    stackConnections()
      .then((items) => {
        if (!live) return;
        setOptions(items);
        const { account, region, profile, stacks } = items[0];
        setTarget({ account, region, profile });
        setStack(stacks[root] || current[root]?.stack_name || "");
      })
      .catch((e) => {
        if (live) warn(String(e));
      })
      .finally(() => {
        if (live) wait(false);
      });
    return () => {
      live = false;
    };
  }, []);
  const selection = options.findIndex(
    (t) =>
      t.account === target.account &&
      t.region === target.region &&
      t.profile === target.profile,
  );
  const valid =
    /^[0-9]{12}$/.test(target.account) &&
    /^[a-z]{2}(-[a-z]+)+-[0-9]+$/.test(target.region);
  const ready = valid && /^[a-zA-Z][a-zA-Z0-9-]{0,127}$/.test(stack.trim());
  function clear() {
    warn("");
    show(undefined);
    notify("");
  }
  function changeConnection(t: typeof target) {
    clear();
    setPage(undefined);
    setTarget(t);
    setStack("");
  }
  async function fetchStack(action: "list" | "more" | "inputs") {
    clear();
    wait(action);
    try {
      if (action === "inputs") {
        show(
          await request<Preview>("runs/" + runId + "/cfn/inputs", "POST", {
            ...target,
            root,
            stack: stack.trim(),
          }),
        );
      } else {
        const next = await request<Page>("cfn/stacks", "POST", {
          ...target,
          token: action === "more" ? page?.token : undefined,
        });
        const names =
          action === "more"
            ? [...(page?.stacks || []), ...next.stacks]
            : next.stacks;
        setPage({ ...next, stacks: [...new Set(names)].sort() });
      }
    } catch (e) {
      warn(e instanceof Error ? e.message : String(e));
    } finally {
      wait(false);
    }
  }
  if (!root) return null;
  const previous = current[root]?.parameters || {};
  const entries = Object.entries(preview?.parameters || {});
  const merged = { ...previous, ...preview?.parameters };
  return (
    <details className="stack-import">
      <summary>実スタックから取得</summary>
      <p>
        「AWS・AI 設定」の接続先を利用できます。一覧または設定の取得時だけ AWS
        に接続します。
      </p>
      <fieldset disabled={!!busy}>
        <label>
          反映先テンプレート
          <select
            value={root}
            onChange={(e) => {
              clear();
              const id = e.target.value;
              setRoot(id);
              setStack(
                options[selection]?.stacks[id] || current[id]?.stack_name || "",
              );
            }}
          >
            {roots.map((id) => (
              <option key={id} value={id}>
                {schema[id].file}（{id}）
              </option>
            ))}
          </select>
        </label>
        {options.length > 1 && (
          <label>
            登録済みの接続先
            <select
              value={selection}
              onChange={(e) => {
                const { account, region, profile, stacks } =
                  options[Number(e.target.value)];
                changeConnection({ account, region, profile });
                setStack(stacks[root] || "");
              }}
            >
              <option disabled value={-1}>
                手入力
              </option>
              {options.map((t, i) => (
                <option key={i} value={i}>
                  {t.account || "未設定"} / {t.region} / {t.profile || "既定"}
                </option>
              ))}
            </select>
          </label>
        )}
        <div className="pairs">
          <label>
            AWSアカウントID
            <input
              inputMode="numeric"
              maxLength={12}
              placeholder="12桁"
              value={target.account}
              onChange={(e) =>
                changeConnection({ ...target, account: e.target.value.trim() })
              }
            />
          </label>
          <label>
            取得リージョン
            <input
              value={target.region}
              placeholder="ap-northeast-1"
              onChange={(e) =>
                changeConnection({ ...target, region: e.target.value.trim() })
              }
            />
          </label>
        </div>
        <label>
          AWS プロファイル
          <input
            value={target.profile}
            placeholder="既定の認証情報"
            autoComplete="off"
            onChange={(e) =>
              changeConnection({ ...target, profile: e.target.value })
            }
          />
        </label>
        <div className="stack-actions">
          <button disabled={!valid} onClick={() => fetchStack("list")}>
            スタック一覧を取得
          </button>
          {page?.token && (
            <button onClick={() => fetchStack("more")}>続きを取得</button>
          )}
          {page && (
            <small>
              {page.stacks.length} 件{page.token ? "（続きあり）" : ""}
            </small>
          )}
        </div>
        {!!page?.stacks.length && (
          <label>
            スタック一覧
            <select
              value={page.stacks.includes(stack) ? stack : ""}
              onChange={(e) => {
                clear();
                setStack(e.target.value);
              }}
            >
              <option value="">一覧から選択</option>
              {page.stacks.map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          </label>
        )}
        <label>
          スタック名
          <input
            value={stack}
            placeholder="一覧から選択、または直接入力"
            autoComplete="off"
            onChange={(e) => {
              clear();
              setStack(e.target.value);
            }}
          />
        </label>
        <div className="stack-actions">
          <button disabled={!ready} onClick={() => fetchStack("inputs")}>
            設定を取得
          </button>
          {!valid && (
            <small>12桁のアカウントIDとリージョンを指定してください。</small>
          )}
        </div>
        {preview && (
          <div className="stack-preview" ref={result}>
            <h3>
              {preview.stack_name} → {schema[root].file}
            </h3>
            <p>
              {preview.account_id} / {preview.region}　パラメータ{" "}
              {entries.length} 件、除外 {preview.skipped} 件
            </p>
            {entries.length > 0 && (
              <dl>
                {entries.map(([name, value]) => (
                  <div key={name}>
                    <dt>
                      {name}
                      {Object.hasOwn(previous, name) &&
                        previous[name] !== value && <strong> 上書き</strong>}
                    </dt>
                    <dd>{value === "" ? "（空文字）" : value}</dd>
                  </div>
                ))}
              </dl>
            )}
            <p>
              スタック名、アカウントID、リージョンと上記の値を反映します。NoEcho・機密項目・型の不一致などは除外し、一覧にない項目の入力は保持します。
            </p>
            <div className="stack-actions">
              <button onClick={() => show(undefined)}>取り消す</button>
              {Object.keys(merged).length > 200 ? (
                <p role="alert">
                  パラメータが200件を超えるため、入力を減らしてください。
                </p>
              ) : (
                <button
                  className="primary"
                  onClick={() => {
                    apply(root, {
                      account_id: preview.account_id,
                      region: preview.region,
                      stack_name: preview.stack_name,
                      parameters: merged,
                    });
                    notify(
                      schema[root].file +
                        " に反映しました。入力内容を確認し「ローカル再解析」を押してください。",
                    );
                    show(undefined);
                  }}
                >
                  解析条件に反映
                </button>
              )}
            </div>
          </div>
        )}
      </fieldset>
      {busy && <p role="status">読み込み中…</p>}
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
    </details>
  );
}
