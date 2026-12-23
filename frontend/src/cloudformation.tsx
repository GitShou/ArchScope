import { useEffect, useRef, useState } from "react";
export type Schema = Record<
  string,
  {
    file: string;
    region?: string;
    fields: Record<
      string,
      { type: string; required: boolean; choices: string[] }
    >;
  }
>;
export type Inputs = Record<
  string,
  { region?: string; parameters: Record<string, string> }
>;
export function Parameters({
  schema,
  initial,
  close,
  apply,
}: {
  schema: Schema;
  initial: Inputs;
  close: () => void;
  apply: (value: Inputs) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [list, set] = useState<Inputs>(initial);
  const [search, filter] = useState("");
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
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
          機密情報は入力しないでください。指定はページ内で保持し、解決されたリソース名や設定は履歴に残ります。
        </p>
        <label>
          パラメータを検索
          <input
            type="search"
            value={search}
            onChange={(e) => filter(e.target.value)}
          />
        </label>
        {Object.entries(schema).map(([id, root]) => {
          const item = list[id] || { parameters: {} };
          return (
            <section key={id} className="target">
              <h3>{root.file}</h3>
              <small>{id}</small>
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
                      {f.choices.length ? (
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
        <button onClick={() => set({})}>指定をリセット</button>
        <button className="primary" onClick={() => apply(list)}>
          ローカル再解析
        </button>
      </div>
    </dialog>
  );
}
