import { useEffect, useRef, useState } from "react";
import { StackImport } from "./StackImport";
import { templateCaption, type StackRepositories } from "./stackLabels";
export type Schema = Record<
  string,
  {
    file: string;
    stack_name?: string;
    children?: Schema;
    region?: string;
    fields: Record<
      string,
      { type: string; required: boolean; choices: string[] }
    >;
  }
>;
export type Inputs = Record<
  string,
  {
    region?: string;
    stack_name?: string;
    account_id?: string;
    parameters: Record<string, string>;
  }
>;
export function Parameters({
  runId,
  schema,
  repositories,
  initial,
  close,
  apply,
}: {
  runId: number;
  schema: Schema;
  repositories: StackRepositories;
  initial: Inputs;
  close: () => void;
  apply: (value: Inputs) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [list, set] = useState<Inputs>(initial);
  const [pending, setPending] = useState("");
  const [reset, resetForm] = useState(0);
  const [additional, add] = useState<Schema>({});
  const templates = {
    ...schema,
    ...Object.assign({}, ...Object.values(schema).map((s) => s.children ?? {})),
    ...additional,
  } as Schema;
  const [search, filter] = useState("");
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  const invalid = Object.values(list).some(
    (item) =>
      (item.account_id && !/^[0-9]{12}$/.test(item.account_id)) ||
      (item.stack_name &&
        !/^[a-zA-Z][a-zA-Z0-9-]{0,127}$/.test(item.stack_name)) ||
      Object.keys(item.parameters).length > 200,
  );
  return (
    <dialog className="settings" ref={dialog} onCancel={close}>
      <div className="heading">
        <h2>CloudFormation の解析条件</h2>
        <button onClick={close}>閉じる</button>
      </div>
      <fieldset>
        <p>
          空欄は設定ファイルまたはテンプレートの既定値を使用します。値がない項目は未確定のまま解析します。
        </p>
        <p>
          機密情報は入力しないでください。指定はページ内で保持し、指定したスタック名、解決されたリソース名や設定は履歴に残ります。
        </p>
        <StackImport
          key={runId + "-" + reset}
          pending={setPending}
          schema={templates}
          repositories={repositories}
          runId={runId}
          current={list}
          apply={(next, children) => {
            add((prev) => ({ ...prev, ...children }));
            set((prev) => ({ ...prev, ...next }));
            filter("");
          }}
        />
        <label>
          パラメータを検索
          <input
            type="search"
            value={search}
            onChange={(e) => filter(e.target.value)}
          />
        </label>
        {Object.entries(templates).map(([id, root]) => {
          const item = list[id] || { parameters: {} };
          if (id.includes("/") && !list[id] && !search) return null;
          return (
            <section key={id} className="target">
              <h3 title={"内部 ID " + id}>
                {id.includes("/") && "子スタック ・ "}
                {templateCaption(id, templates, repositories)}
              </h3>
              <label>
                解析リージョン
                <input
                  placeholder={root.region || "例　us-east-1"}
                  value={item.region ?? ""}
                  onChange={(e) =>
                    set({
                      ...list,
                      [id]: { ...item, region: e.target.value || undefined },
                    })
                  }
                />
              </label>
              <div className="pairs">
                <label>
                  解析スタック名
                  <input
                    placeholder="設定ファイルの指定を使用"
                    value={item.stack_name ?? ""}
                    onChange={(e) =>
                      set({
                        ...list,
                        [id]: {
                          ...item,
                          stack_name: e.target.value || undefined,
                        },
                      })
                    }
                  />
                </label>
                <label>
                  解析アカウントID
                  <input
                    placeholder="未指定"
                    inputMode="numeric"
                    maxLength={12}
                    value={item.account_id ?? ""}
                    onChange={(e) =>
                      set({
                        ...list,
                        [id]: {
                          ...item,
                          account_id: e.target.value || undefined,
                        },
                      })
                    }
                  />
                </label>
              </div>
              {Object.entries(root.fields)
                .filter(([name]) =>
                  name.toLowerCase().includes(search.toLowerCase()),
                )
                .map(([name, f]) => {
                  function update(value: string, empty = false) {
                    const parameters = { ...item.parameters };
                    if (value || empty) parameters[name] = value;
                    else delete parameters[name];
                    set({ ...list, [id]: { ...item, parameters } });
                  }
                  return (
                    <div className="cfn-field" key={name}>
                      <label htmlFor={JSON.stringify([id, name])}>
                        {name}{" "}
                        <small>
                          {f.type}
                          {f.required ? " ・ 既定値なし" : ""}
                        </small>
                      </label>
                      {f.type === "String" &&
                        (!f.choices.length || f.choices.includes("")) && (
                          <button
                            type="button"
                            aria-pressed={item.parameters[name] === ""}
                            onClick={(e) => {
                              e.preventDefault();
                              update("", item.parameters[name] !== "");
                            }}
                          >
                            {item.parameters[name] === ""
                              ? "空文字を解除"
                              : "空文字を指定"}
                          </button>
                        )}
                      {f.choices.length &&
                      !f.type.startsWith("List<") &&
                      f.type !== "CommaDelimitedList" ? (
                        <select
                          id={JSON.stringify([id, name])}
                          value={item.parameters[name] ?? ""}
                          onChange={(e) => update(e.target.value)}
                        >
                          <option value="">
                            {item.parameters[name] === ""
                              ? "空文字"
                              : "指定なし"}
                          </option>
                          {f.choices.filter(Boolean).map((c, i) => (
                            <option key={i} value={c}>
                              {c}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <input
                          id={JSON.stringify([id, name])}
                          placeholder={
                            item.parameters[name] === "" ? "空文字" : "指定なし"
                          }
                          autoComplete="off"
                          maxLength={1024}
                          value={item.parameters[name] ?? ""}
                          onChange={(e) => update(e.target.value)}
                        />
                      )}
                    </div>
                  );
                })}
            </section>
          );
        })}
      </fieldset>
      <div className="heading">
        <button
          onClick={() => {
            set({});
            add({});
            setPending("");
            filter("");
            resetForm(reset + 1);
          }}
        >
          指定をリセット
        </button>
        {pending && <small role="status">{pending}</small>}
        {invalid && (
          <small role="alert">
            アカウントは12桁、スタック名は英字始まりの英数字とハイフン、パラメータは200件以内です。
          </small>
        )}
        <button
          className="primary"
          disabled={invalid || !!pending}
          onClick={() => apply(list)}
        >
          ローカル再解析
        </button>
      </div>
    </dialog>
  );
}
