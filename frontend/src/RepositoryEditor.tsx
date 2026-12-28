import { useState } from "react";
import { request } from "./settings";
import {
  changeSource,
  projectDate,
  sourcePayload,
  validateSource,
  type Connection,
  type DraftSource,
  type Refs,
} from "./projectForm";

export type Perform = (
  status: string,
  action: () => Promise<void>,
) => Promise<void>;
type Update = (patch: Partial<DraftSource>) => void;

function GitChoices({
  source,
  update,
  perform,
}: {
  source: DraftSource;
  update: Update;
  perform: Perform;
}) {
  const local = source.connection === "local";
  const [branches, listBranches] = useState<Refs>();
  const [history, listCommits] = useState<{ branch: string; result: Refs }>();
  const [localBranch, chooseLocalBranch] = useState("main");
  const [localBusy, setLocalBusy] = useState(false);
  const [localNotice, setLocalNotice] = useState("");
  const branch = local ? localBranch : source.branch;
  const commits = history?.branch === branch ? history.result : undefined;
  const selectedCommit = source.commit.trim().toLowerCase();
  const changeBranch = (next: string) => {
    listCommits(undefined);
    setLocalNotice("");
    if (local) chooseLocalBranch(next);
    else update({ branch: next });
  };
  async function inspect(kind: "branches" | "commits") {
    const list = kind === "branches";
    const label = list ? "ブランチ" : "コミット";
    const status = label + "を取得中…";
    const issue = validateSource(source, kind);
    async function load() {
      if (issue) throw Error(issue);
      if (list) listBranches(undefined);
      listCommits(undefined);
      const data = await request<Refs>("projects/git", "POST", {
        ...sourcePayload(source),
        commit: "",
        branch: list ? "" : branch.trim(),
      });
      if (list) {
        listBranches(data);
        if (local && data.branches.length && !data.branches.includes(branch))
          chooseLocalBranch(data.branches[0]);
      } else listCommits({ branch, result: data });
      if (local)
        setLocalNotice(
          data[kind].length
            ? ""
            : label + "がありません。Git の履歴がなくても保存できます。",
        );
    }
    if (!local) return perform(status, load);
    // Local history is optional and never changes the working folder being saved.
    if (issue) return setLocalNotice(issue);
    setLocalBusy(true);
    setLocalNotice(status);
    try {
      await load();
    } catch {
      setLocalNotice(
        label +
          "一覧を取得できませんでした。Git 管理外のフォルダーも保存できます。",
      );
    } finally {
      setLocalBusy(false);
    }
  }
  return (
    <>
      <div className="ref-selection">
        <div>
          <label>
            {local ? "閲覧するブランチ" : "ブランチ"}
            <input
              value={branch}
              disabled={localBusy}
              autoComplete="off"
              spellCheck={false}
              onChange={(e) => changeBranch(e.target.value)}
            />
          </label>
          <button
            type="button"
            disabled={localBusy}
            onClick={() => inspect("branches")}
          >
            ブランチ一覧を取得
          </button>
          {branches && (
            <label>
              ブランチ一覧（{branches.branches.length} 件）
              <select
                disabled={localBusy || !branches.branches.length}
                value={branches.branches.includes(branch) ? branch : ""}
                onChange={(e) => changeBranch(e.target.value)}
              >
                <option disabled value="">
                  ブランチを選択
                </option>
                {branches.branches.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
              {branches.truncated && (
                <small>
                  一部を表示しています。未掲載のブランチは直接入力できます。
                </small>
              )}
            </label>
          )}
        </div>
        <div>
          {!local && (
            <label>
              コミット（空欄で最新）
              <input
                placeholder="完全な ID（40桁または64桁）"
                autoComplete="off"
                spellCheck={false}
                value={source.commit}
                onChange={(e) => update({ commit: e.target.value })}
              />
            </label>
          )}
          <button
            type="button"
            disabled={localBusy || !branch.trim()}
            onClick={() => inspect("commits")}
          >
            コミット一覧を取得
          </button>
          {commits && !local && (
            <label>
              コミット一覧（{commits.commits.length} 件）
              <select
                value={selectedCommit}
                onChange={(e) => update({ commit: e.target.value })}
              >
                <option value="">ブランチの最新を使用</option>
                {selectedCommit &&
                  !commits.commits.some((c) => c.id === selectedCommit) && (
                    <option value={selectedCommit}>一覧外の入力値を使用</option>
                  )}
                {commits.commits.map((c) => (
                  <option key={c.id} value={c.id}>
                    {projectDate(c.date)} ・ {c.id.slice(0, 12)}
                  </option>
                ))}
              </select>
              {commits.truncated && (
                <small>
                  一部を表示しています。未掲載の ID は直接入力できます。
                </small>
              )}
            </label>
          )}
        </div>
      </div>
      {local && localNotice && <p role="status">{localNotice}</p>}
      {local && commits && (
        <div className="local-commits">
          <p>
            {branch} のコミット（{commits.commits.length} 件
            {commits.truncated && "・一部のみ"}）
          </p>
          {commits.commits.map((c) => (
            <div key={c.id}>
              <time dateTime={c.date}>{projectDate(c.date)}</time>{" "}
              <code>{c.id}</code>
            </div>
          ))}
        </div>
      )}
      {!local && source.revision && (
        <p>
          取得済み　{source.revision.length === 64 ? "SHA-256" : "SHA-1"}　
          <code>{source.revision}</code>
        </p>
      )}
    </>
  );
}

type RepositoryProps = {
  row: DraftSource;
  index: number;
  locked: boolean;
  gitlab: boolean;
  perform: Perform;
  pick?: () => void;
  picking?: number;
  change: (source: DraftSource) => void;
  remove?: () => void;
};
export function RepositoryEditor({
  row,
  index,
  locked,
  gitlab,
  perform,
  pick,
  picking,
  change,
  remove,
}: RepositoryProps) {
  const update: Update = (p) => change(changeSource(row, p));
  const local = row.connection === "local";
  const lab = row.connection === "gitlab";
  const refs = (
    <GitChoices
      key={JSON.stringify([row.connection, row.path, row.url])}
      source={row}
      update={update}
      perform={perform}
    />
  );
  return (
    <section
      className="project-source"
      aria-label={"リポジトリ " + (index + 1)}
    >
      <div className="project-row">
        <h3>リポジトリ {index + 1}</h3>
        {remove && (
          <button type="button" onClick={remove}>
            追加を取り消す
          </button>
        )}
      </div>
      <div className="pairs">
        <label>
          リポジトリ ID
          <input
            disabled={locked}
            value={row.id}
            spellCheck={false}
            onChange={(e) => update({ id: e.target.value })}
          />
        </label>
        <label>
          Git の接続先
          <select
            value={row.connection}
            onChange={(e) =>
              update({ connection: e.target.value as Connection })
            }
          >
            <option value="local">ローカルフォルダー</option>
            <option value="github">公開 GitHub</option>
            <option value="github_private">非公開 GitHub</option>
            {gitlab && (
              <option value="gitlab">社内 GitLab（セルフホスト）</option>
            )}
          </select>
        </label>
      </div>
      {local ? (
        <>
          <div className="folder-row">
            <label>
              ローカルフォルダー（絶対パス・相対パス）
              <input
                placeholder="例　C:\project\orders または examples/orders"
                autoComplete="off"
                spellCheck={false}
                value={row.path}
                onChange={(e) => update({ path: e.target.value })}
              />
            </label>
            {pick && (
              <button
                type="button"
                onClick={pick}
                disabled={picking !== undefined && picking !== index}
              >
                {picking === index ? "選択をキャンセル" : "フォルダーを選択"}
              </button>
            )}
          </div>
          {picking === index && (
            <p role="status">
              Windows
              の選択画面でフォルダーを指定するか、パスを直接入力してください。
            </p>
          )}
          {row.path.trim() && (
            <details className="project-refs">
              <summary>ローカル Git のブランチ・コミットを確認</summary>
              <p>
                履歴の閲覧のみです。解析対象は未コミットの変更を含む現在の作業フォルダーです。
              </p>
              {refs}
            </details>
          )}
        </>
      ) : (
        <>
          <label>
            {lab
              ? "GitLab HTTPS クローンURL"
              : row.connection === "github_private"
                ? "非公開 GitHub URL"
                : "公開 GitHub URL"}
            <input
              autoComplete="off"
              spellCheck={false}
              placeholder={
                lab
                  ? "https://gitlab.example.co.jp/group/team/repo.git"
                  : "https://github.com/owner/repo"
              }
              value={row.url}
              onChange={(e) => update({ url: e.target.value })}
            />
          </label>
          <p>
            {row.connection !== "github" &&
              "Git Credential Manager に登録済みの認証を使います。"}
            URL にユーザー名・パスワード・トークンを含めないでください。
          </p>
          {row.url.trim() && (
            <>
              {gitlab &&
                !lab &&
                !row.url.trim().startsWith("https://github.com/") && (
                  <p>
                    社内リポジトリは「Git の接続先」で「社内
                    GitLab」を選択してください。
                  </p>
                )}
              {refs}
            </>
          )}
        </>
      )}
    </section>
  );
}
