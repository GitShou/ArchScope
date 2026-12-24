import { useState } from "react";
import {
  projectDate,
  projectRows,
  projectUrl,
  type Catalog,
  type ProjectFilter,
  type SavedProject,
} from "./projectForm";

export type ProjectAction = "edit" | "duplicate" | "delete" | "export";

export function MigrationSummary({ migration }: Pick<Catalog, "migration">) {
  if (migration?.version !== 1 || !migration.projects.length) return null;
  return (
    <details className="project-migration">
      <summary>移行結果を確認（{migration.projects.length} 件）</summary>
      <p>
        移行時点の一覧です。復旧用コピー{migration.backup ? "あり" : "なし"}。
        同じ ID の登録は別々に引き継ぎます。
      </p>
      <table>
        <thead>
          <tr>
            <th>移行元</th>
            <th>移行後の ID</th>
            <th>履歴</th>
            <th>図</th>
          </tr>
        </thead>
        <tbody>
          {migration.projects.map((row) => (
            <tr key={row.id}>
              <td>
                {row.environment === "company" ? "旧会社" : "旧個人"} ・{" "}
                {row.original_id}
              </td>
              <td>
                {row.id}
                {row.conflict && <small>（同名登録あり）</small>}
              </td>
              <td>{row.runs} 件</td>
              <td>{row.layouts} 件</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

function sourceSummary(project: SavedProject) {
  const kinds = new Set(
    project.repositories.map((repo) =>
      repo.gitlab
        ? "社内 GitLab"
        : repo.github_private
          ? "非公開 GitHub"
          : repo.url
            ? "公開 GitHub"
            : "ローカル",
    ),
  );
  return (
    [...kinds].join("・") +
    (project.repositories.some((repo) => repo.url)
      ? "（Git は保存時に取得）"
      : "")
  );
}

export function ProjectDashboard({
  projects,
  active,
  act,
}: {
  projects: SavedProject[];
  active: string;
  act: (action: ProjectAction, project: SavedProject) => void;
}) {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<ProjectFilter>("all");
  const rows = projectRows(projects, query, filter);
  const analysed = projects.filter((p) => p.summary?.latest).length;
  return (
    <>
      <div className="project-filters">
        <label>
          プロジェクトを検索
          <input
            type="search"
            value={query}
            placeholder="プロジェクト ID・リポジトリ ID"
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
        <label>
          解析状況
          <select
            value={filter}
            onChange={(e) => setFilter(e.target.value as ProjectFilter)}
          >
            <option value="all">すべて（{projects.length}）</option>
            <option value="analysed">解析済み（{analysed}）</option>
            <option value="new">未解析（{projects.length - analysed}）</option>
          </select>
        </label>
      </div>
      <div className="project-row">
        <h3>登録済みのプロジェクト</h3>
        <small role="status">{rows.length} 件 ・ 最終解析が新しい順</small>
      </div>
      {!rows.length && (
        <p>該当するプロジェクトはありません。検索条件を変更してください。</p>
      )}
      {rows.map((project) => {
        const latest = project.summary?.latest;
        return (
          <section
            className="project-entry"
            key={project.id}
            aria-label={project.id}
          >
            <div>
              <div className="project-name">
                <a href={projectUrl(project.id)}>{project.id}</a>
                {project.id === active && <small>表示中</small>}
                <span
                  className="project-state"
                  data-state={
                    !latest ? "empty" : latest.partial ? "partial" : "ready"
                  }
                >
                  {!latest
                    ? "未解析"
                    : latest.partial
                      ? "部分解析"
                      : "解析済み"}
                </span>
              </div>
              <p>
                {project.repositories.length} リポジトリ
                {latest && (
                  <>
                    {" "}
                    ・ <span>{latest.count} リソース</span> ・ 履歴{" "}
                    {project.summary?.runs} 件
                  </>
                )}
              </p>
              <p>{sourceSummary(project)}</p>
              {latest && (
                <small>
                  最終解析　
                  <time dateTime={latest.stamp}>
                    {projectDate(latest.stamp)}
                  </time>
                </small>
              )}
            </div>
            <div className="project-actions">
              <button type="button" onClick={() => act("edit", project)}>
                編集・更新
              </button>
              <button type="button" onClick={() => act("duplicate", project)}>
                複製
              </button>
              <button type="button" onClick={() => act("export", project)}>
                設定をエクスポート
              </button>
              <button
                className="project-danger"
                type="button"
                onClick={() => act("delete", project)}
              >
                削除
              </button>
            </div>
          </section>
        );
      })}
      <p>
        設定ファイルにはフォルダーのパスや接続先が含まれます。認証情報、AI
        設定、追加の照合先、履歴、図の編集は含まれません。
      </p>
    </>
  );
}
