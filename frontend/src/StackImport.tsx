import { useEffect, useState, useRef, useLayoutEffect } from "react";
import type { Inputs, Schema } from "./cloudformation";
import { templateCaption, type StackRepositories } from "./stackLabels";
import { request, stackConnections } from "./settings";
import { stackPage, stackPreviewSession } from "./stackImportState";

type Item = {
  stack_name: string;
  parent: string;
  logical: string;
  root: string;
  parameters: Record<string, string>;
  skipped: number;
  reasons: Record<string, number>;
};
type Preview = {
  preview_id: string;
  items: Item[];
  warnings: string[];
  calls: number;
  children: Schema;
};
type Page = { stacks: string[]; token?: string };
type Connections = Awaited<ReturnType<typeof stackConnections>>;

export function StackImport({
  schema,
  repositories,
  runId,
  pending,
  current,
  apply,
}: {
  schema: Schema;
  repositories: StackRepositories;
  runId: number;
  pending: (message: string) => void;
  current: Inputs;
  apply: (next: Inputs, children: Schema) => void;
}) {
  const roots = Object.keys(schema);
  const [query, filter] = useState("");
  const [selected, pick] = useState<string[]>([]);
  const [nested, includeChildren] = useState(true);
  const [bindings, bind] = useState<Record<string, string>>({});
  const [checks, setChecks] = useState<Record<string, boolean>>({});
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
  const session = useRef<ReturnType<typeof stackPreviewSession> | null>(null);
  useLayoutEffect(() => {
    const owner = stackPreviewSession((id) => {
      void request("runs/" + runId + "/cfn/discard", "POST", {
        preview_id: id,
      }).catch(() => {});
    });
    session.current = owner;
    return () => owner.close();
  }, [runId]);
  const previewId = preview?.preview_id;
  useEffect(() => {
    if (!previewId) return;
    result.current?.scrollIntoView({ block: "center" });
  }, [previewId]);
  const [busy, wait] = useState<
    "init" | "list" | "more" | "inputs" | "match" | false
  >("init");
  useLayoutEffect(() => {
    pending(
      busy && busy !== "init"
        ? "実スタックの取得・照合中です。"
        : preview
          ? "取得内容を反映するか取り消してください。"
          : "",
    );
  }, [preview, busy, pending]);
  const [matchRow, setMatchRow] = useState("");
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
        const mapped = Object.fromEntries(
          roots.flatMap((id) => (stacks[id] ? [[stacks[id], id]] : [])),
        );
        bind(mapped);
        if (roots.length === 1)
          setStack(stacks[roots[0]] || current[roots[0]]?.stack_name || "");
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
  const requireProfile = options[0]?.requireProfile ?? true;
  const valid =
    (!requireProfile || !!target.profile.trim()) &&
    /^[0-9]{12}$/.test(target.account) &&
    /^[a-z]{2}(-[a-z]+)+-[0-9]+$/.test(target.region);
  const names = [
    ...new Set([...selected, ...stack.split(/[\s,、]+/).filter(Boolean)]),
  ];
  const ready =
    valid &&
    names.length > 0 &&
    names.length <= 200 &&
    names.every((n) => /^[a-zA-Z][a-zA-Z0-9-]{0,127}$/.test(n));
  const matches = (page?.stacks || []).filter((n) =>
    n.toLowerCase().includes(query.trim().toLowerCase()),
  );
  const templates = { ...schema, ...preview?.children };
  function label(id: string) {
    return templateCaption(id, templates, repositories);
  }
  function clear() {
    session.current?.clear();
    setMatchRow("");
    warn("");
    show(undefined);
    notify("");
  }
  function isChecked(item: Item) {
    if (!item.root) return false;
    return Object.hasOwn(checks, item.stack_name)
      ? checks[item.stack_name]
      : !item.skipped || Object.keys(item.parameters).length > 0;
  }
  function bindingsFor(names: string[], values: Record<string, string>) {
    return Object.fromEntries(
      names
        .filter((n) => Object.hasOwn(values, n) && values[n])
        .map((n) => [n, values[n]]),
    );
  }
  async function changeBinding(name: string, root: string, fromRow = false) {
    setMatchRow(fromRow ? name : "");
    const updated = { ...bindings, [name]: root };
    warn("");
    notify("");
    if (!preview || !preview.items.some((item) => item.stack_name === name)) {
      bind(updated);
      return;
    }
    wait("match");
    try {
      const data = await request<Preview>(
        "runs/" + runId + "/cfn/rematch",
        "POST",
        {
          preview_id: preview.preview_id,
          bindings: bindingsFor(
            preview.items.map((item) => item.stack_name),
            updated,
          ),
        },
      );
      bind(updated);
      show(data);
    } catch (e) {
      warn(e instanceof Error ? e.message : String(e));
    } finally {
      wait(false);
    }
  }
  function changeConnection(t: typeof target) {
    clear();
    setPage(undefined);
    pick([]);
    bind({});
    filter("");
    setTarget(t);
    setStack("");
  }
  async function fetchStack(action: "list" | "more" | "inputs") {
    const owner = session.current;
    if (!owner) return;
    clear();
    wait(action);
    try {
      if (action === "inputs") {
        const data = await request<Preview>(
          "runs/" + runId + "/cfn/batch",
          "POST",
          {
            ...target,
            stacks: names,
            nested,
            bindings: bindingsFor(names, bindings),
          },
          owner.signal,
        );
        if (!owner.accept(data.preview_id)) return;
        // Only explicitly requested stacks had bindings in this fresh batch.
        const updated = { ...bindings };
        for (const item of data.items) {
          if (!names.includes(item.stack_name)) delete updated[item.stack_name];
        }
        bind(updated);
        setChecks({});
        show(data);
      } else {
        const next = await request<Page>(
          "cfn/stacks",
          "POST",
          {
            ...target,
            token: action === "more" ? page?.token : undefined,
          },
          owner.signal,
        );
        if (owner.signal.aborted) return;
        const merged = stackPage(
          action === "more" ? (page?.stacks ?? []) : [],
          next.stacks,
          selected,
        );
        setPage({ ...next, stacks: merged.stacks });
        pick(merged.selected);
        const removed = selected.length - merged.selected.length;
        if (removed)
          notify(
            "再取得した一覧にない " + removed + " 件の選択を解除しました。",
          );
      }
    } catch (e) {
      if (!owner.signal.aborted)
        warn(e instanceof Error ? e.message : String(e));
    } finally {
      if (!owner.signal.aborted) wait(false);
    }
  }
  if (!roots.length) return null;
  const feedback = (
    <>
      {busy && (
        <p role="status">
          {busy === "match" ? "取得済みの設定で再照合中…" : "読み込み中…"}
        </p>
      )}
      {error && <p role="alert">{error}</p>}
    </>
  );
  const chosen = preview?.items.filter(isChecked) || [];
  const duplicates =
    new Set(chosen.map((item) => item.root)).size !== chosen.length;
  const next: Inputs = {};
  for (const item of chosen)
    next[item.root] = {
      stack_name: item.stack_name,
      account_id: target.account,
      region: target.region,
      parameters: { ...current[item.root]?.parameters, ...item.parameters },
    };
  const overflow =
    Object.keys({ ...current, ...next }).length > 200 ||
    Object.values(next).some((v) => Object.keys(v.parameters).length > 200);
  return (
    <details className="stack-import">
      <summary>実スタックから取得</summary>
      <p>
        「AWS・AI 設定」の接続先を利用できます。一覧または設定の取得時だけ AWS
        に接続します。指定したプロファイルの SSO
        期限が切れている場合は、ブラウザーでの承認後に取得を続けます。
      </p>
      <fieldset disabled={!!busy}>
        {options.length > 1 && (
          <label>
            登録済みの接続先
            <select
              value={selection}
              onChange={(e) => {
                const { account, region, profile, stacks } =
                  options[Number(e.target.value)];
                changeConnection({ account, region, profile });
                bind(
                  Object.fromEntries(
                    roots.flatMap((id) =>
                      stacks[id] ? [[stacks[id], id]] : [],
                    ),
                  ),
                );
              }}
            >
              <option disabled value={-1}>
                手入力
              </option>
              {options.map((t, i) => (
                <option key={i} value={i}>
                  {t.account || "未設定"} / {t.region} /{" "}
                  {t.profile || (requireProfile ? "未設定" : "既定")}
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
            required={requireProfile}
            placeholder={
              requireProfile ? "プロファイル名（必須）" : "既定の認証情報"
            }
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
        {page && (
          <>
            <label>
              スタック名で絞り込み
              <input
                type="search"
                value={query}
                placeholder="名前の一部を入力"
                onChange={(e) => filter(e.target.value)}
              />
            </label>
            <div className="stack-actions">
              <small>
                一致 {matches.length} 件　選択 {selected.length} 件
              </small>
              <button
                disabled={!matches.length}
                onClick={() => {
                  clear();
                  pick([...new Set([...selected, ...matches])]);
                }}
              >
                絞り込み結果を選択
              </button>
              <button
                disabled={!selected.length}
                onClick={() => {
                  clear();
                  pick([]);
                }}
              >
                選択を解除
              </button>
            </div>
            <div className="stack-list" role="group" aria-label="スタック一覧">
              {matches.map((name) => (
                <label key={name}>
                  <input
                    type="checkbox"
                    checked={selected.includes(name)}
                    onChange={(e) => {
                      clear();
                      pick(
                        e.target.checked
                          ? [...selected, name]
                          : selected.filter((n) => n !== name),
                      );
                    }}
                  />
                  {name}
                </label>
              ))}
              {!matches.length && (
                <p>取得済みの一覧に一致するスタックがありません。</p>
              )}
            </div>
          </>
        )}
        <label>
          スタック名を直接入力
          <input
            value={stack}
            placeholder="複数指定はカンマまたは空白で区切る"
            autoComplete="off"
            onChange={(e) => {
              clear();
              setStack(e.target.value);
            }}
          />
        </label>
        <label className="stack-check">
          <input
            type="checkbox"
            checked={nested}
            onChange={(e) => {
              clear();
              includeChildren(e.target.checked);
            }}
          />
          子スタックを再帰的に取得
        </label>
        {names.length > 0 && names.length <= 200 && (
          <details open={names.length <= 3}>
            <summary>反映先テンプレート（{names.length} 件）</summary>
            <p>取得後も反映先を変更できます。取得済みの設定で再照合します。</p>
            {names.map((n) => (
              <label key={n}>
                {n}
                <select
                  aria-label={n + " の反映先"}
                  value={Object.hasOwn(bindings, n) ? bindings[n] : ""}
                  onChange={(e) => changeBinding(n, e.target.value)}
                >
                  <option value="">自動照合</option>
                  {roots.map((id) => (
                    <option key={id} value={id}>
                      {label(id)}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </details>
        )}
        <div className="stack-actions">
          <button disabled={!ready} onClick={() => fetchStack("inputs")}>
            設定を取得
          </button>
          {requireProfile && !target.profile.trim() ? (
            <small>AWS プロファイル名を指定してください。</small>
          ) : !valid ? (
            <small>12桁のアカウントIDとリージョンを指定してください。</small>
          ) : names.length > 200 ? (
            <small role="alert">200スタック以内で選択してください。</small>
          ) : (
            !ready && (
              <small>一覧から選択するか、スタック名を入力してください。</small>
            )
          )}
        </div>
        {preview && (
          <div className="stack-preview" ref={result}>
            <h3>取得結果　{preview.items.length} スタック</h3>
            <p>
              {target.account} / {target.region}　API 呼び出し {preview.calls}{" "}
              回
            </p>
            {preview.warnings.map((msg, i) => (
              <p role="alert" key={i}>
                {msg}
              </p>
            ))}
            {preview.items.map((item) => {
              const entries = Object.entries(item.parameters);
              return (
                <div className="stack-item" key={item.stack_name}>
                  <label className="stack-check">
                    <input
                      type="checkbox"
                      disabled={!item.root}
                      checked={isChecked(item)}
                      onChange={(e) =>
                        setChecks({
                          ...checks,
                          [item.stack_name]: e.target.checked,
                        })
                      }
                    />
                    <b>{item.stack_name}</b>
                  </label>
                  {item.parent && (
                    <small>
                      親　{item.parent}　／　論理ID　{item.logical}
                    </small>
                  )}
                  <p>
                    {item.root
                      ? "→ " + label(item.root)
                      : "反映先を特定できません。対象テンプレートを確認してください。"}
                    <br />
                    取込可能 {entries.length} 件　除外 {item.skipped} 件
                  </p>
                  {(!item.root ||
                    (!entries.length && item.skipped > 0) ||
                    Object.hasOwn(bindings, item.stack_name)) && (
                    <label>
                      反映先テンプレート
                      <select
                        value={
                          Object.hasOwn(bindings, item.stack_name)
                            ? bindings[item.stack_name]
                            : ""
                        }
                        aria-label={item.stack_name + " の反映先を変更"}
                        onChange={(e) =>
                          changeBinding(item.stack_name, e.target.value, true)
                        }
                      >
                        <option value="">自動照合</option>
                        {roots.map((id) => (
                          <option key={id} value={id}>
                            {label(id)}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                  {matchRow === item.stack_name && feedback}
                  {item.skipped > 0 && (
                    <p className="stack-reasons">
                      {Object.entries(item.reasons)
                        .map(([key, n]) => key + " " + n + "件")
                        .join(" ／ ")}
                    </p>
                  )}
                  {item.root && !entries.length && item.skipped > 0 && (
                    <p role="alert">
                      全項目が除外されました。選択するとスタック名・アカウント・リージョンだけを反映します。
                    </p>
                  )}
                  {!!entries.length && (
                    <details open={preview.items.length === 1}>
                      <summary>取り込む値を確認</summary>
                      <dl>
                        {entries.map(([name, value]) => (
                          <div key={name}>
                            <dt>
                              {name}
                              {Object.hasOwn(
                                current[item.root]?.parameters || {},
                                name,
                              ) &&
                                current[item.root].parameters[name] !==
                                  value && <strong> 上書き</strong>}
                            </dt>
                            <dd>{value === "" ? "（空文字）" : value}</dd>
                          </div>
                        ))}
                      </dl>
                    </details>
                  )}
                </div>
              );
            })}
            <p>
              チェックしたスタックの名前・アカウント・リージョンと取込可能な値を反映します。ほかの入力は保持します。
            </p>
            {duplicates && (
              <p role="alert">
                反映先が重複しています。同じテンプレートには1件だけ選択してください。
              </p>
            )}
            {overflow && (
              <p role="alert">
                スタック数と各スタックのパラメータ数は200件までです。
              </p>
            )}
            <div className="stack-actions">
              <button onClick={clear}>取り消す</button>
              <button
                disabled={!chosen.length || duplicates || overflow}
                className="primary"
                onClick={() => {
                  clear();
                  apply(next, preview.children);
                  notify(
                    chosen.length +
                      " 件を反映しました。入力内容を確認し「ローカル再解析」を押してください。",
                  );
                }}
              >
                解析条件に反映（{chosen.length} 件）
              </button>
            </div>
          </div>
        )}
      </fieldset>
      {!matchRow && feedback}
      {message && <p role="status">{message}</p>}
    </details>
  );
}
