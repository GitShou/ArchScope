import { useEffect, useRef, useState } from "react";
import { request } from "./settings";
type Repo = {
  id: string;
  path: string;
  url: string;
  gitlab?: boolean;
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
type Catalog = {
  workspace: string;
  projects: Project[];
  launcher: boolean;
  picker: boolean;
  gitlab: boolean;
};
export function Projects({ close }: { close?: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [list, set] = useState<Catalog>();
  const [item, edit] = useState<Project>({ id: "", repositories: [initial()] });
  const [existing, lock] = useState(false);
  const [busy, wait] = useState(false);
  const [error, alert] = useState("");
  useEffect(() => {
    ref.current?.showModal();
    request<Catalog>("projects")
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
  const [picking, setPicking] = useState(false);
  async function pick(i: number) {
    setPicking(true);
    alert("");
    try {
      const { path } = await request<{ path: string }>(
        "projects/folder",
        "POST",
      );
      if (!path) return;
      const name = path.split(/[\\/]/).pop() || "";
      edit({
        id: item.id || (/^[A-Za-z][\w-]{0,59}$/.test(name) ? name : ""),
        repositories: item.repositories.map((r, j) =>
          i === j ? { ...r, path } : r,
        ),
      });
    } catch (e) {
      alert(String(e));
    } finally {
      setPicking(false);
    }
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
          gitlab: !!r.gitlab,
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
  const content = (
    <>
      <div className="heading">
        <h2>{close ? "プロジェクト" : "リポジトリを選択"}</h2>
        {close && (
          <button disabled={busy || picking} onClick={close}>
            閉じる
          </button>
        )}
      </div>
      <fieldset disabled={busy || picking || !list}>
        <p>
          作業フォルダー　{list?.workspace}　
          {close && (
            <a href="/">
              {list?.launcher ? "選択画面へ" : "起動時のプロジェクト"}
            </a>
          )}
        </p>
        {!!list?.projects.length && <h3>登録済みのプロジェクト</h3>}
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
              ローカルフォルダー（絶対パス・相対パス）
              <input
                placeholder="例　C:\project\orders または examples/orders"
                value={r.path}
                disabled={!!r.url || r.gitlab}
                onChange={(e) => update(i, { path: e.target.value })}
              />
            </label>
            {list?.picker && !r.url && !r.gitlab && (
              <button className="browse" onClick={() => pick(i)}>
                フォルダーを選択
              </button>
            )}
            {list?.gitlab && !r.path && (
              <label>
                Git の接続先
                <select
                  value={r.gitlab ? "gitlab" : "github"}
                  onChange={(e) =>
                    update(i, {
                      gitlab: e.target.value === "gitlab",
                      revision: undefined,
                    })
                  }
                >
                  <option value="github">公開 GitHub</option>
                  <option value="gitlab">社内 GitLab（セルフホスト）</option>
                </select>
              </label>
            )}
            <label>
              {r.gitlab ? "GitLab HTTPS クローンURL" : "または公開 GitHub URL"}
              <input
                autoComplete="off"
                spellCheck={false}
                placeholder={
                  r.gitlab
                    ? "https://gitlab.example.co.jp/group/team/repo.git"
                    : "https://github.com/owner/repo"
                }
                value={r.url}
                disabled={!!r.path}
                onChange={(e) => update(i, { url: e.target.value })}
              />
            </label>
            {list?.gitlab &&
              !r.gitlab &&
              r.url &&
              !r.url.trim().startsWith("https://github.com/") && (
                <p>
                  社内リポジトリの場合は「Git の接続先」を「社内
                  GitLab」に変更してください。
                </p>
              )}
            {r.gitlab && (
              <p>
                Git Credential Manager に登録済みの認証を使います。URL
                にユーザー名・パスワード・トークンを含めないでください。
              </p>
            )}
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
            保存時に指定したリポジトリを取得・更新します。作業中のファイルは変更しません。
          </p>
        )}
      </fieldset>
      <div className="heading">
        <span role="alert">
          {picking ? "Windowsの画面でフォルダーを選択してください" : error}
        </span>
        <button
          className="primary"
          disabled={
            !list ||
            busy ||
            picking ||
            !item.id ||
            item.repositories.some((r) => !r.id || (!r.path && !r.url))
          }
          onClick={save}
        >
          {busy
            ? "処理中…"
            : remote
              ? "Git 取得・保存して開く"
              : "保存して開く"}
        </button>
      </div>
    </>
  );
  if (!close)
    return (
      <div className="launcher">
        <header>
          <strong>◇ ArchScope</strong>
          <span>プロジェクト</span>
        </header>
        <div className="settings">{content}</div>
      </div>
    );
  return (
    <dialog
      className="settings"
      ref={ref}
      onCancel={(e) => (busy || picking ? e.preventDefault() : close())}
    >
      {content}
    </dialog>
  );
}
