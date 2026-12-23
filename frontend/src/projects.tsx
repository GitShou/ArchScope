import { useEffect, useRef, useState } from "react";
import { request } from "./settings";
type Repo = {
  id: string;
  path: string;
  url: string;
  branch: string;
  commit: string;
  revision?: string;
};
type Project = { id: string; repositories: Repo[] };
const initial = (): Repo => ({
  id: "main",
  path: "",
  url: "",
  branch: "main",
  commit: "",
});
const url = (id: string) => "/p/" + encodeURIComponent(id) + "/";
export function Projects({ close }: { close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [list, set] = useState<{ workspace: string; projects: Project[] }>();
  const [item, edit] = useState<Project>({ id: "", repositories: [initial()] });
  const [existing, lock] = useState(false);
  const [busy, wait] = useState(false);
  const [error, alert] = useState("");
  useEffect(() => {
    ref.current?.showModal();
    request<{ workspace: string; projects: Project[] }>("projects")
      .then(set)
      .catch((e) => alert(String(e)));
  }, []);
  const remote = item.repositories.some((x) => x.url);
  function update(i: number, patch: Partial<Repo>) {
    edit({
      ...item,
      repositories: item.repositories.map((r, j) =>
        i === j ? { ...r, ...patch } : r,
      ),
    });
  }
  async function save() {
    wait(true);
    alert("");
    try {
      if (!existing && list?.projects.some((x) => x.id === item.id))
        throw Error("登録済みのIDです。編集から開いてください。");
      await request("projects", "POST", {
        id: item.id,
        repositories: item.repositories.map((r) => ({
          id: r.id,
          path: r.path,
          url: r.url,
          branch: r.branch,
          commit: r.commit,
        })),
      });
      location.assign(url(item.id));
    } catch (e) {
      alert(String(e));
      wait(false);
    }
  }
  return (
    <dialog
      className="settings"
      ref={ref}
      onCancel={(e) => (busy ? e.preventDefault() : close())}
    >
      <div className="heading">
        <h2>プロジェクト</h2>
        <button disabled={busy} onClick={close}>
          閉じる
        </button>
      </div>
      <fieldset disabled={busy || !list}>
        <p>
          作業フォルダー　{list?.workspace}　
          <a href="/">起動時のプロジェクト</a>
        </p>
        {list?.projects.map((x) => (
          <div key={x.id} className="heading">
            <a href={url(x.id)}>
              {x.id}　・　{x.repositories.length} リポジトリ
            </a>
            <button
              onClick={() => {
                edit(x);
                lock(true);
                alert("");
              }}
            >
              編集・更新
            </button>
          </div>
        ))}
        <h3>{existing ? "プロジェクトの編集" : "新規プロジェクト"}</h3>
        {existing && (
          <button
            onClick={() => {
              edit({ id: "", repositories: [initial()] });
              lock(false);
            }}
          >
            新規作成に戻る
          </button>
        )}
        <label>
          プロジェクト ID
          <input
            placeholder="英字で始まる英数字・ハイフン・下線"
            disabled={existing}
            value={item.id}
            onChange={(e) => edit({ ...item, id: e.target.value })}
          />
        </label>
        {item.repositories.map((r, i) => (
          <section className="target" key={i}>
            <label>
              リポジトリ ID
              <input
                value={r.id}
                onChange={(e) => update(i, { id: e.target.value })}
              />
            </label>
            <label>
              ローカル相対パス
              <input
                placeholder="例　orders または ."
                value={r.path}
                disabled={!!r.url}
                onChange={(e) => update(i, { path: e.target.value })}
              />
            </label>
            <label>
              または公開 GitHub URL
              <input
                placeholder="https://github.com/owner/repo"
                value={r.url}
                disabled={!!r.path}
                onChange={(e) => update(i, { url: e.target.value })}
              />
            </label>
            {r.url && (
              <>
                <div className="pairs">
                  <label>
                    ブランチ
                    <input
                      value={r.branch}
                      onChange={(e) => update(i, { branch: e.target.value })}
                    />
                  </label>
                  <label>
                    コミット（空欄で最新）
                    <input
                      placeholder="SHA-1（40桁）またはSHA-256（64桁）"
                      spellCheck={false}
                      value={r.commit}
                      onChange={(e) => update(i, { commit: e.target.value })}
                    />
                  </label>
                </div>
                {r.revision && (
                  <p>
                    取得済み　{r.revision.length === 64 ? "SHA-256" : "SHA-1"}　
                    <code>{r.revision}</code>
                  </p>
                )}
              </>
            )}
            {i > 0 &&
              !list?.projects.find((x) => x.id === item.id)?.repositories[
                i
              ] && (
                <button
                  onClick={() =>
                    edit({
                      ...item,
                      repositories: item.repositories.filter((_, j) => i !== j),
                    })
                  }
                >
                  追加を取り消す
                </button>
              )}
          </section>
        ))}
        <button
          onClick={() =>
            edit({
              ...item,
              repositories: [
                ...item.repositories,
                { ...initial(), id: "repo" + (item.repositories.length + 1) },
              ],
            })
          }
        >
          ＋ リポジトリ追加
        </button>
        {remote && (
          <p>
            保存時に登録した公開リポジトリを取得・更新します。作業中のファイルは変更しません。
          </p>
        )}
      </fieldset>
      <div className="heading">
        <span role="alert">{error}</span>
        <button
          className="primary"
          disabled={!list || busy || !item.id}
          onClick={save}
        >
          {busy
            ? "処理中…"
            : remote
              ? "Git 取得・保存して開く"
              : "保存して開く"}
        </button>
      </div>
    </dialog>
  );
}
