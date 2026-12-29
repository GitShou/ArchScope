import { useEffect, useRef, useState } from "react";
import { request } from "./settings";
import { GuideLink } from "./GuideLink";
import {
  AwsCheckProgress,
  PrimaryAwsFields,
  useProfileCheck,
} from "./PrimaryAwsFields";
import {
  ProjectDashboard,
  MigrationSummary,
  type ProjectAction,
} from "./ProjectDashboard";
import { RepositoryEditor } from "./RepositoryEditor";
import {
  folderName,
  idError,
  newSource,
  nextRepoId,
  projectDraft,
  projectEndpoint,
  projectError,
  projectUrl,
  savePayload,
  type Catalog,
  type DraftSource,
  type ProjectSettings,
  type SavedProject,
} from "./projectForm";
import "./projects.css";

type Page = "dashboard" | "new" | "edit" | "import" | "duplicate" | "delete";
const titles: Record<Page, string> = {
  dashboard: "プロジェクト",
  new: "新規プロジェクト",
  edit: "プロジェクトの編集",
  import: "インポート設定の確認",
  duplicate: "プロジェクトの複製",
  delete: "プロジェクトの削除",
};
function message(error: unknown) {
  const text = error instanceof Error ? error.message : "";
  return !text || text.includes("[object Object]")
    ? "プロジェクトの設定内容を確認してください。"
    : text;
}
async function downloadSettings(project: SavedProject) {
  const data = await request<ProjectSettings>(
    projectEndpoint(project, "export"),
  );
  const link = document.createElement("a");
  const blob = new Blob([JSON.stringify(data, null, 2)], {
    type: "application/json",
  });
  const url = URL.createObjectURL(blob);
  link.href = url;
  link.download = "archscope-" + project.id + ".json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function Projects({ close }: { close?: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const chooser = useRef<HTMLInputElement>(null);
  const projectIdField = useRef<HTMLInputElement>(null);
  const picker = useRef<AbortController | null>(null);
  const [picking, setPicking] = useState<number>();
  const [catalog, setCatalog] = useState<Catalog>();
  const [page, setPage] = useState<Page>("new");
  const [form, setForm] = useState(() => projectDraft());
  const [busy, wait] = useState("");
  const [error, warn] = useState("");
  const [copyId, setCopyId] = useState("");
  const [notice, setNotice] = useState("");
  const active = location.pathname.match(/^\/p\/([A-Za-z0-9_-]+)\//)?.[1] ?? "";
  const current = catalog?.projects.find((p) => p.id === form.id);
  const existing = page === "edit";
  const editing = existing || page === "new" || page === "import";
  const remote = form.repositories.some((r) => r.connection !== "local");
  const profileCheck = useProfileCheck(request, () => {
    warn("");
    setNotice("");
  });
  const locked = !!busy || !!profileCheck.checking || !catalog;

  function show(next: Page, project?: SavedProject) {
    profileCheck.clear();
    setForm(projectDraft(project));
    setCopyId("");
    setPage(next);
    warn("");
    setNotice("");
    if (dialog.current) dialog.current.scrollTop = 0;
    else window.scrollTo(0, 0);
  }
  async function perform(status: string, run: () => Promise<void>) {
    picker.current?.abort();
    wait(status);
    warn("");
    setNotice("");
    try {
      await run();
    } catch (e) {
      warn(message(e));
    } finally {
      wait("");
    }
  }
  async function refresh() {
    const list = await request<Catalog>("projects");
    setCatalog(list);
    show(list.projects.length ? "dashboard" : "new");
  }
  useEffect(() => {
    dialog.current?.showModal();
    void perform("プロジェクトを読み込み中…", refresh);
  }, []);

  function changeSource(i: number, source: DraftSource, picked = false) {
    setForm({
      ...form,
      id: picked && !form.id ? folderName(source.path) : form.id,
      repositories: form.repositories.map((row, j) => (i === j ? source : row)),
    });
    warn("");
  }
  // Editing the form, leaving this page, or saving makes any pending result stale.
  useEffect(() => () => picker.current?.abort(), [form, page]);
  async function pick(i: number) {
    if (picker.current) {
      picker.current.abort();
      return;
    }
    const ctrl = new AbortController();
    picker.current = ctrl;
    setPicking(i);
    warn("");
    setNotice("");
    try {
      const { path } = await request<{ path: string }>(
        "projects/folder",
        "POST",
        undefined,
        ctrl.signal,
      );
      if (path && !ctrl.signal.aborted)
        changeSource(i, { ...form.repositories[i], path }, true);
    } catch (e) {
      if (!ctrl.signal.aborted) warn(message(e));
    } finally {
      picker.current = null;
      setPicking(undefined);
    }
  }
  function save() {
    if (!catalog) return;
    const err = projectError(form, catalog.projects, existing);
    if (err) {
      warn(err);
      if (!existing && idError(form.id, catalog.projects))
        projectIdField.current?.focus();
      return;
    }
    return perform(remote ? "Git 取得・保存中…" : "保存中…", async () => {
      const payload = savePayload(form, existing ? current : false);
      await profileCheck.beforeSave(
        payload.aws,
        existing ? current?.aws : undefined,
      );
      await request("projects", "POST", payload);
      location.assign(projectUrl(payload.id));
    });
  }
  function act(action: ProjectAction, project: SavedProject) {
    if (action === "export")
      return perform("設定を書き出しています…", () =>
        downloadSettings(project),
      );
    show(action, project);
  }
  function importSettings(file: File) {
    return perform("設定を確認中…", async () => {
      let input: unknown;
      try {
        input = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
      } catch {
        throw Error(
          "設定ファイルを読み込めません。エクスポートした JSON を選択してください。",
        );
      }
      if (
        !input ||
        typeof input !== "object" ||
        !("version" in input) ||
        input.version !== 1 ||
        !("project" in input)
      )
        throw Error(
          "プロジェクト設定の形式またはバージョンに対応していません。",
        );
      const data = await request<ProjectSettings>(
        "projects/preview",
        "POST",
        input,
      );
      show("import", data.project);
    });
  }
  function duplicate() {
    if (!catalog || !current) return;
    const err = idError(copyId, catalog.projects);
    if (err) {
      warn(err);
      return;
    }
    return perform("複製中…", async () => {
      const id = copyId.trim();
      await request(projectEndpoint(current, "duplicate"), "POST", { id });
      location.assign(projectUrl(id));
    });
  }
  function remove() {
    if (!current) return;
    return perform("登録を削除中…", async () => {
      await request(projectEndpoint(current), "DELETE");
      if (active === current.id) {
        location.assign("/");
        return;
      }
      const remaining =
        catalog?.projects.filter((p) => p.id !== current.id) ?? [];
      if (catalog) setCatalog({ ...catalog, projects: remaining });
      show(remaining.length ? "dashboard" : "new");
      try {
        await refresh();
      } catch (e) {
        warn("一覧の再取得に失敗しました。" + message(e));
      }
      setNotice(current.id + " を削除しました。");
    });
  }

  const content = (
    <>
      <div className="heading">
        <div className="project-name">
          {catalog && page !== "dashboard" && !!catalog.projects.length && (
            <button disabled={locked} onClick={() => show("dashboard")}>
              ← 一覧
            </button>
          )}
          <h2>
            {!close && !catalog?.projects.length && page === "new"
              ? "リポジトリを選択"
              : titles[page]}
          </h2>
        </div>
        <div className="project-actions">
          {close && <GuideLink />}
          {(page === "dashboard" || page === "new") && (
            <>
              <input
                ref={chooser}
                type="file"
                accept=".json,application/json"
                hidden
                aria-label="プロジェクト設定ファイル"
                onChange={(event) => {
                  const file = event.currentTarget.files?.[0];
                  event.currentTarget.value = "";
                  if (file) void importSettings(file);
                }}
              />
              <button
                disabled={locked}
                onClick={() => chooser.current?.click()}
              >
                設定をインポート
              </button>
            </>
          )}
          {page === "dashboard" && (
            <>
              <button
                disabled={locked}
                onClick={() => perform("一覧を読み込み中…", refresh)}
              >
                一覧を再読み込み
              </button>
              <button
                className="primary"
                disabled={locked}
                onClick={() => show("new")}
              >
                ＋ 新規作成
              </button>
            </>
          )}
          {page === "edit" && (
            <button disabled={locked} onClick={() => show("new")}>
              新規作成に戻る
            </button>
          )}
          {close && (
            <button
              disabled={!!busy || !!profileCheck.checking}
              onClick={close}
            >
              閉じる
            </button>
          )}
        </div>
      </div>
      {catalog && (
        <fieldset disabled={locked} key={page}>
          <p className="project-location">
            作業フォルダー　{catalog.workspace}
            {close && !profileCheck.checking && (
              <a href="/">
                {catalog.launcher ? "選択画面へ" : "起動時のプロジェクト"}
              </a>
            )}
          </p>
          {(page === "dashboard" || !catalog.projects.length) && (
            <MigrationSummary migration={catalog.migration} />
          )}
          {page === "dashboard" && (
            <ProjectDashboard
              projects={catalog.projects}
              active={active}
              act={act}
            />
          )}
          {editing && (
            <>
              {page === "new" && (
                <p>
                  {!catalog.projects.length &&
                    "最初のプロジェクトを作成します。"}
                  ローカルフォルダーか Git
                  リポジトリを登録してください。解析はプロジェクトを開いてから開始できます。
                </p>
              )}
              {page === "import" && (
                <p className="project-notice">
                  設定を読み込みました。まだ登録・取得していません。保存前に新しい
                  ID、リポジトリ、AWS の主対象を確認してください。
                </p>
              )}
              <label className="project-id">
                プロジェクト ID
                <input
                  ref={projectIdField}
                  aria-required="true"
                  placeholder="英字で始まる英数字・ハイフン・下線"
                  disabled={existing}
                  value={form.id}
                  spellCheck={false}
                  onChange={(e) => {
                    setForm({ ...form, id: e.target.value });
                    warn("");
                  }}
                />
              </label>
              {page === "import" && current && (
                <p>同じ ID が登録済みです。別の ID に変更してください。</p>
              )}
              {form.repositories.map((row, i) => {
                const registered =
                  existing && i < (current?.repositories.length || 0);
                return (
                  <RepositoryEditor
                    key={i}
                    row={row}
                    index={i}
                    locked={registered}
                    gitlab={catalog.gitlab}
                    perform={perform}
                    pick={catalog.picker ? () => pick(i) : undefined}
                    picking={picking}
                    change={(source) => changeSource(i, source)}
                    remove={
                      i === 0 || registered
                        ? undefined
                        : () =>
                            setForm({
                              ...form,
                              repositories: form.repositories.filter(
                                (_, j) => i !== j,
                              ),
                            })
                    }
                  />
                );
              })}
              <button
                disabled={form.repositories.length >= 30}
                onClick={() =>
                  setForm({
                    ...form,
                    repositories: [
                      ...form.repositories,
                      newSource(nextRepoId(form.repositories)),
                    ],
                  })
                }
              >
                ＋ リポジトリ追加
              </button>
              <h3>AWS の主対象</h3>
              <PrimaryAwsFields
                value={form.aws}
                probe={profileCheck}
                disabled={picking !== undefined}
                onChange={(aws) => {
                  profileCheck.clear();
                  setForm({ ...form, aws });
                  warn("");
                }}
              />
              {remote && (
                <p>
                  保存時にリモートリポジトリを取得・更新します。通常の解析では取得済みの版を使い、Git
                  には接続しません。
                </p>
              )}
            </>
          )}
          {page === "duplicate" && current && (
            <>
              <p>
                「{current.id}
                」のリポジトリと設定を複製します。解析履歴や図の編集は引き継ぎません。
              </p>
              <label className="project-id">
                複製先のプロジェクト ID
                <input
                  value={copyId}
                  spellCheck={false}
                  onChange={(e) => {
                    setCopyId(e.target.value);
                    warn("");
                  }}
                />
              </label>
            </>
          )}
          {page === "delete" && current && (
            <>
              <h3>「{current.id}」を削除しますか？</h3>
              <p>
                このプロジェクトの登録・設定・図の編集・解析履歴（
                {current.summary?.runs ?? 0}{" "}
                件）を削除します。この操作は取り消せません。
              </p>
              <p>元のファイルと取得済みの Git キャッシュは残ります。</p>
            </>
          )}
        </fieldset>
      )}
      {(page !== "dashboard" || busy || error || notice) && (
        <div className="heading project-footer">
          {profileCheck.checking ? (
            <AwsCheckProgress probe={profileCheck} />
          ) : error ? (
            <span role="alert">{error}</span>
          ) : (
            <span role="status">{busy || notice}</span>
          )}
          <div className="project-actions">
            {!catalog && error && (
              <button
                disabled={!!busy}
                onClick={() => perform("読み込み中…", refresh)}
              >
                再読込
              </button>
            )}
            {["delete", "duplicate", "import"].includes(page) && (
              <button
                disabled={locked}
                onClick={() =>
                  show(catalog?.projects.length ? "dashboard" : "new")
                }
              >
                キャンセル
              </button>
            )}
            {editing && (
              <button
                className="primary"
                disabled={
                  locked ||
                  picking !== undefined ||
                  form.repositories.some((r) => !r.id || !(r.path || r.url))
                }
                onClick={save}
              >
                {busy
                  ? "処理中…"
                  : remote
                    ? "Git 取得・保存して開く"
                    : "保存して開く"}
              </button>
            )}
            {page === "duplicate" && (
              <button
                className="primary"
                disabled={locked || !copyId.trim()}
                onClick={duplicate}
              >
                複製して開く
              </button>
            )}
            {page === "delete" && (
              <button
                className="project-confirm-delete"
                disabled={locked}
                onClick={remove}
              >
                プロジェクトを削除
              </button>
            )}
          </div>
        </div>
      )}
    </>
  );

  if (!close)
    return (
      <div className="launcher">
        <header>
          <strong>◇ ArchScope</strong>
          <span>プロジェクト</span>
          <GuideLink />
        </header>
        <div className="settings project-screen">{content}</div>
      </div>
    );
  return (
    <dialog
      className="settings project-screen"
      ref={dialog}
      onCancel={(e) =>
        busy || profileCheck.checking ? e.preventDefault() : close()
      }
    >
      {content}
    </dialog>
  );
}
