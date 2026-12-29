export type Source = {
  id: string;
  path: string;
  url: string;
  gitlab?: boolean;
  github_private?: boolean;
  branch: string;
  commit: string;
  revision?: string;
};
export type Connection = "local" | "github" | "github_private" | "gitlab";
export type DraftSource = Pick<
  Source,
  "id" | "path" | "url" | "branch" | "commit" | "revision"
> & {
  connection: Connection;
};
export type Refs = {
  branches: string[];
  commits: { id: string; date: string }[];
  truncated: boolean;
};
export type PrimaryAws = {
  enabled: boolean;
  account: string;
  profile: string;
  region: string;
};
export type SavedProject = {
  id: string;
  revision?: string;
  repositories: Source[];
  aws?: PrimaryAws;
  summary?: {
    runs: number;
    latest: { stamp: string; count: number; partial: boolean } | null;
  };
};
export type Catalog = {
  workspace: string;
  projects: SavedProject[];
  launcher: boolean;
  picker: boolean;
  gitlab: boolean;
  migration?: {
    version: 1;
    backup: boolean;
    projects: {
      id: string;
      original_id: string;
      environment: "company" | "personal";
      runs: number;
      layouts: number;
      conflict: boolean;
    }[];
  };
};
export type ProjectSettings = { version: 1; project: SavedProject };
export type ProjectForm = {
  id: string;
  repositories: DraftSource[];
  aws: PrimaryAws;
};
export type ProjectFilter = "all" | "analysed" | "new";

export function projectDraft(project?: SavedProject): ProjectForm {
  return {
    id: project?.id ?? "",
    repositories: project
      ? project.repositories.map(editSource)
      : [newSource()],
    aws: {
      enabled: false,
      account: "",
      region: "",
      profile: "",
      ...project?.aws,
    },
  };
}
function registrationRevision(project?: SavedProject) {
  if (!project?.revision || !/^[a-f0-9]{64}$/.test(project.revision))
    throw Error("登録情報を確認できません。画面を再読み込みしてください。");
  return project.revision;
}
export function projectEndpoint(
  project: SavedProject,
  action?: "duplicate" | "export",
) {
  const path = "projects/" + encodeURIComponent(project.id);
  return (
    path +
    (action ? "/" + action : "") +
    "?revision=" +
    registrationRevision(project)
  );
}
export function savePayload(
  project: ProjectForm,
  existing: SavedProject | false | undefined,
) {
  const { enabled, profile, region, account } = project.aws;
  return {
    id: project.id.trim(),
    repositories: project.repositories.map(sourcePayload),
    aws: {
      enabled,
      profile: profile.trim(),
      region: region.trim(),
      account: account.trim(),
    },
    ...(existing === false
      ? { create_only: true }
      : { create_only: false, revision: registrationRevision(existing) }),
  };
}
type AwsDestination = Omit<PrimaryAws, "enabled">;

export function awsChecksForSave(
  primary: PrimaryAws,
  previous?: Partial<PrimaryAws>,
  additional: AwsDestination[] = [],
  savedAdditional: AwsDestination[] = [],
) {
  const key = (t?: Partial<AwsDestination>) =>
    JSON.stringify([t?.account?.trim(), t?.region?.trim(), t?.profile?.trim()]);
  const saved = new Set(savedAdditional.map(key));
  const checks: { index: number; target: AwsDestination }[] = [];
  const seen = new Set<string>();
  [primary, ...additional].forEach((target, index) => {
    const id = key(target);
    const changed =
      index === 0
        ? id !== key(previous) || (primary.enabled && !previous?.enabled)
        : !saved.has(id);
    if (
      changed &&
      target.account.trim() &&
      target.region.trim() &&
      target.profile.trim() &&
      !seen.has(id)
    ) {
      checks.push({ index, target });
      seen.add(id);
    }
  });
  return checks;
}

export function scopeError({ account, region, profile, enabled }: PrimaryAws) {
  if (enabled && !profile.trim())
    return "照合を有効にする場合は AWS プロファイル名が必要です。";
  if (
    profile.trim().startsWith("-") ||
    /^(?:AKIA|ASIA)[A-Z0-9]{16}$/.test(profile.trim()) ||
    !/^[\p{Alphabetic}\p{M}\p{Nd}\p{Pc}\p{Join_Control}. @+-]*$/u.test(
      profile.trim(),
    ) ||
    Array.from(profile.trim()).length > 128
  )
    return "AWS プロファイル名を確認してください。アクセスキーは入力しないでください。";
  if ((enabled || account.trim()) && !/^[0-9]{12}$/.test(account.trim()))
    return "AWS アカウント ID は12桁で指定してください。";
  if (
    (enabled || region.trim()) &&
    (region.trim().length > 64 ||
      !/^[a-z]{2}(-[a-z]+)+-[0-9]+$/.test(region.trim()))
  )
    return "AWS リージョンは ap-northeast-1 などの形式で指定してください。";
}
export function idError(id: string, projects: SavedProject[]) {
  if (!id.trim()) return "プロジェクト ID を入力してください。";
  if (!projectId.test(id.trim()))
    return "プロジェクト ID は英字で始まる英数字・ハイフン・下線で60文字以内にしてください。";
  if (projects.some((p) => p.id === id.trim()))
    return "登録済みの ID です。別のプロジェクト ID を指定してください。";
}
export function projectError(
  form: ProjectForm,
  projects: SavedProject[],
  existing: boolean,
) {
  const id = idError(form.id, existing ? [] : projects);
  if (id) return id;
  const seen = new Set<string>();
  for (const [i, source] of form.repositories.entries()) {
    const issue = validateSource(source);
    if (issue) return "リポジトリ " + (i + 1) + " ・ " + issue;
    if (seen.has(source.id.trim())) return "リポジトリ ID が重複しています。";
    seen.add(source.id.trim());
  }
  return scopeError(form.aws);
}
export function projectRows(
  projects: SavedProject[],
  query: string,
  filter: ProjectFilter,
) {
  const search = query.trim().toLowerCase();
  return projects
    .filter(
      (project) =>
        (filter === "all" ||
          !!project.summary?.latest === (filter === "analysed")) &&
        (project.id.toLowerCase().includes(search) ||
          project.repositories.some((r) =>
            r.id.toLowerCase().includes(search),
          )),
    )
    .sort(
      (a, b) =>
        (b.summary?.latest?.stamp ?? "").localeCompare(
          a.summary?.latest?.stamp ?? "",
        ) || a.id.localeCompare(b.id),
    );
}
export const projectUrl = (id: string) => "/p/" + encodeURIComponent(id) + "/";
export const projectDate = (stamp: string) =>
  new Date(stamp).toLocaleString("ja-JP", {
    dateStyle: "medium",
    timeStyle: "short",
  });
export const projectId = /^[A-Za-z][A-Za-z0-9_-]{0,59}$/;
export function folderName(path: string) {
  const name = path.split(/[\\/]/).pop() || "";
  return projectId.test(name) ? name : "";
}
export function nextRepoId(rows: { id: string }[]) {
  let index = rows.length + 1;
  while (rows.some((row) => row.id === "repo" + index)) index++;
  return "repo" + index;
}
export function newSource(
  id = "main",
  connection: Connection = "local",
): DraftSource {
  return { id, connection, path: "", url: "", branch: "main", commit: "" };
}
export function editSource(repo: Source): DraftSource {
  const {
    id,
    path = "",
    url = "",
    branch = "main",
    commit = "",
    revision,
  } = repo;
  const connection = repo.gitlab
    ? "gitlab"
    : repo.github_private
      ? "github_private"
      : url
        ? "github"
        : "local";
  return { id, connection, path, url, branch, commit, revision };
}
export function changeSource(
  current: DraftSource,
  patch: Partial<DraftSource>,
): DraftSource {
  if (patch.connection && patch.connection !== current.connection)
    return newSource(current.id, patch.connection);
  const next = { ...current, ...patch };
  if (
    current.branch !== next.branch ||
    current.url !== next.url ||
    current.path !== next.path
  )
    next.commit = "";
  if (
    current.url !== next.url ||
    current.branch !== next.branch ||
    current.path !== next.path ||
    current.commit !== next.commit
  )
    delete next.revision;
  return next;
}
export function sourcePayload(source: DraftSource): Source {
  const local = source.connection === "local";
  return {
    id: source.id.trim(),
    path: local ? source.path.trim() : "",
    url: local ? "" : source.url.trim(),
    gitlab: source.connection === "gitlab",
    github_private: source.connection === "github_private",
    branch: local ? "main" : source.branch.trim(),
    commit: local ? "" : source.commit.trim(),
  };
}
export function validateSource(
  source: DraftSource,
  action: "save" | "branches" | "commits" = "save",
) {
  const r = sourcePayload(source);
  if (!projectId.test(r.id))
    return "リポジトリ ID は英字で始まる英数字・ハイフン・下線で60文字以内にしてください。";
  if (source.connection === "local")
    return r.path ? undefined : "ローカルフォルダーを指定してください。";
  const validURL = r.gitlab
    ? /^https:\/\/[A-Za-z0-9.-]+(?::[0-9]{1,5})?(?:\/[\w.-]+){2,}\/?$/.test(
        r.url,
      )
    : /^https:\/\/github\.com\/[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$/.test(
        r.url,
      );
  if (!validURL)
    return "接続先の HTTPS URL を確認してください。認証情報は含めないでください。";
  if (action !== "branches" && !r.branch) return "ブランチを指定してください。";
  if (
    action === "save" &&
    r.commit &&
    !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/i.test(r.commit)
  )
    return "コミットは完全な ID（40桁または64桁）で指定してください。";
}
