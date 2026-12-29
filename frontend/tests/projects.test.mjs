import assert from "node:assert/strict";
import test from "node:test";
import { buildSync } from "esbuild";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import {
  currentDraft,
  settingsOptions,
  preferencesPath,
} from "../src/settingsDraft.ts";
import {
  editSource,
  changeSource,
  sourcePayload,
  validateSource,
  folderName,
  nextRepoId,
  projectDraft,
  projectEndpoint,
  savePayload,
  awsChecksForSave,
  scopeError,
  projectError,
  projectRows,
} from "../src/projectForm.ts";

const archive = {
  id: "shop",
  url: "https://github.com/demo/shop.git",
  path: "",
  branch: "stable",
  commit: "f".repeat(40),
  revision: "f".repeat(40),
  github_private: true,
  secret: "NEVER_SEND",
  location: "internal/cache",
};

test("edit public and private GitHub without carrying credentials, cache or returned revisions", () => {
  const repo = editSource(archive);
  assert.equal(repo.connection, "github_private");
  assert.equal(validateSource(repo), undefined);
  const out = sourcePayload(repo);
  assert.equal(out.github_private, true);
  assert.equal(out.gitlab, false);
  assert.equal(out.commit, archive.commit);
  assert.doesNotMatch(
    JSON.stringify(out),
    /NEVER_SEND|location|connection|revision/,
  );
  assert.equal(
    editSource({ ...archive, github_private: undefined }).connection,
    "github",
  );
});

test("switching branch or URL invalidates an earlier checkout and a pinned commit", () => {
  const repo = editSource(archive);
  for (const patch of [
    { branch: "release" },
    { url: "https://github.com/demo/other" },
  ]) {
    const next = changeSource(repo, patch);
    assert.equal(next.revision, undefined);
    assert.equal(next.commit, "");
  }
  assert.equal(
    changeSource(repo, { commit: "1".repeat(64) }).revision,
    undefined,
  );
  assert.equal(repo.commit, archive.commit);
});

test("switching connections cannot transfer a private URL or accidentally pin a local checkout", () => {
  const repo = editSource(archive);
  for (const connection of ["gitlab", "github", "local"]) {
    const next = changeSource(repo, { connection });
    assert.equal(next.url, "");
    assert.equal(next.id, repo.id);
    assert.equal(next.revision, undefined);
  }
  const local = editSource({
    ...archive,
    github_private: false,
    url: "",
    path: "source",
  });
  assert.equal(local.connection, "local");
  assert.equal(sourcePayload(local).commit, "");
  assert.equal(sourcePayload(local).branch, "main");
  const legacy = editSource({ id: "old", path: "src" });
  assert.equal(legacy.commit, "");
  assert.equal(validateSource(legacy), undefined);
});

test("local folders require a project ID but no selected Git branch or commit", () => {
  const draft = projectDraft();
  const folder = draft.repositories[0];
  folder.path = "C:\\案件\\受注 システム";
  folder.branch = "";
  assert.match(projectError(draft, [], false), /プロジェクト ID を入力/);
  draft.id = "orders";
  assert.equal(projectError(draft, [], false), undefined);
  const saved = savePayload(draft, false).repositories[0];
  assert.equal(saved.path, folder.path);
  assert.equal(saved.branch, "main");
  assert.equal(saved.commit, "");
  const remote = changeSource(folder, { connection: "github" });
  remote.url = "https://github.com/demo/shop";
  remote.branch = "";
  draft.repositories[0] = remote;
  assert.match(projectError(draft, [], false), /ブランチ/);
});

test("an invalid remote is blocked before branch lookup or project save", () => {
  for (const url of [
    "https://user:NEVER_SEND@github.com/demo/shop",
    "https://github.com/demo/shop?token=NEVER_SEND",
    "https://github.com.evil.test/demo/shop",
    "https://github.com/demo/shop#NEVER_SEND",
    "http://github.com/demo/shop",
  ]) {
    const err = validateSource(editSource({ ...archive, url }));
    assert.ok(err);
    assert.doesNotMatch(err, /NEVER_SEND/);
  }
  assert.ok(validateSource(editSource({ ...archive, commit: "short" })));
  assert.equal(
    validateSource(editSource({ ...archive, commit: "A".repeat(64) })),
    undefined,
  );
});

test("picker suggests a valid optional ID and new repositories avoid edited IDs", () => {
  assert.equal(folderName("C:\\source\\my-service"), "my-service");
  assert.equal(folderName("source/テスト"), "");
  assert.equal(nextRepoId([{ id: "repo3" }, { id: "main" }]), "repo4");
});

const aws = {
  enabled: true,
  account: "123456789012",
  profile: "demo",
  region: "ap-northeast-1",
};
const sample = {
  id: "Store",
  revision: "a".repeat(64),
  repositories: [archive],
  aws,
  summary: {
    runs: 2,
    latest: { stamp: "2024-01-01T00:00:00Z", count: 0, partial: true },
  },
};
const second = {
  id: "Another",
  repositories: [{ id: "library" }],
  summary: { runs: 0, latest: null },
};

test("new and imported settings never overwrite existing projects or copy history", () => {
  const draft = projectDraft(sample);
  assert.match(projectError(draft, [sample], false), /登録済み/);
  assert.equal(projectError(draft, [sample], true), undefined);
  const copy = savePayload({ ...draft, id: " Copy " }, false);
  assert.equal(copy.id, "Copy");
  assert.equal(copy.create_only, true);
  assert.deepEqual(copy.aws, aws);
  assert.equal(savePayload(draft, sample).create_only, false);
  assert.doesNotMatch(
    JSON.stringify(copy),
    /NEVER_SEND|location|revision|summary|latest/,
  );
  draft.aws.account = "";
  assert.equal(sample.aws.account, aws.account);
  assert.match(projectError(draft, [], false), /12桁/);
});

test("editing, deleting, duplicating and exporting bind the displayed registration, not a checkout", () => {
  const draft = projectDraft(sample);
  const body = savePayload(draft, sample);
  assert.equal(body.revision, sample.revision);
  assert.equal(body.repositories[0].revision, undefined);
  for (const action of [undefined, "duplicate", "export"]) {
    const suffix = action ? "/" + action : "";
    assert.equal(
      projectEndpoint(sample, action),
      "projects/Store" + suffix + "?revision=" + sample.revision,
    );
    for (const revision of [archive.revision, undefined, "", "!".repeat(64)]) {
      const missing = { ...sample, revision };
      assert.throws(() => projectEndpoint(missing, action), /再読み込み/);
      assert.throws(() => savePayload(draft, missing), /再読み込み/);
    }
  }
  assert.throws(() => savePayload(draft, undefined), /再読み込み/);
});

test("AWS opt-in defaults off for old records and requires all fields when enabled", () => {
  for (const draft of [
    projectDraft(),
    projectDraft({ id: "old", repositories: [archive] }),
  ]) {
    assert.equal(draft.aws.enabled, false);
    assert.equal(scopeError(draft.aws), undefined);
  }
  assert.equal(scopeError(aws), undefined);
  assert.equal(scopeError({ ...aws, enabled: false, profile: "" }), undefined);
  assert.match(scopeError({ ...aws, profile: " " }), /プロファイル/);
  assert.match(scopeError({ ...aws, region: "tokyo" }), /リージョン/);
  assert.match(
    scopeError({ ...aws, region: "ap-" + "a".repeat(60) + "-1" }),
    /リージョン/,
  );
  assert.match(scopeError({ ...aws, profile: "key=secret" }), /プロファイル/);
  assert.equal(
    scopeError({ ...aws, profile: "開発用 A+user@example.org" }),
    undefined,
  );
  assert.match(
    scopeError({ ...aws, profile: "AKIA" + "A".repeat(16) }),
    /プロファイル/,
  );
});

test("only a matching server settings revision can restore a tab's draft for settings or stack connections", () => {
  const revision = "a".repeat(64);
  const draft = {
    revision,
    options: {
      account: "111111111111",
      ai: true,
      mode: "verify",
      additional: [{ profile: "old" }],
    },
  };
  const data = {
    settings_revision: revision,
    region: "eu-west-1",
    providers: ["mock"],
    saved: { account: "222222222222", region: "", verify_on_run: false },
  };
  assert.equal(currentDraft(data, draft), draft.options);
  assert.equal(settingsOptions(data, {}, draft), draft.options);
  const changed = { ...data, settings_revision: "b".repeat(64) };
  assert.equal(currentDraft(changed, draft), undefined);
  const next = settingsOptions(changed, {}, draft);
  assert.equal(next.account, "222222222222");
  assert.equal(next.region, "eu-west-1");
  assert.equal(next.mode, "local");
  assert.equal(next.ai, false);
  assert.deepEqual(next.additional, []);
  assert.equal(
    preferencesPath(changed.settings_revision),
    "preferences?revision=" + changed.settings_revision,
  );
  assert.throws(() => preferencesPath(), /開き直し/);
});

test("dashboard keeps zero-count partial analyses and sorts by latest date", () => {
  const recent = {
    ...sample,
    id: "latest",
    summary: {
      runs: 1,
      latest: { stamp: "2024-02-15T00:00:00Z", count: 2, partial: false },
    },
  };
  const items = [second, sample, recent];
  assert.deepEqual(projectRows(items, "", "analysed"), [recent, sample]);
  assert.deepEqual(projectRows(items, "Lib", "new"), [second]);
  assert.deepEqual(projectRows(items, "shop", "all"), [recent, sample]);
  assert.equal(items[0], second);
});

function components(overrides = {}) {
  const bundle = buildSync({
    stdin: {
      contents:
        'export { ProjectDashboard, MigrationSummary } from "./ProjectDashboard";export { PrimaryAwsFields } from "./PrimaryAwsFields";export { RepositoryEditor } from "./RepositoryEditor";export { request } from "./settings";',
      resolveDir: fileURLToPath(new URL("../src/", import.meta.url)),
      loader: "tsx",
    },
    bundle: true,
    write: false,
    format: "cjs",
    platform: "node",
    packages: "external",
    jsx: "automatic",
  });
  const module = { exports: {} };
  runInNewContext(bundle.outputFiles[0].text, {
    module,
    require: createRequire(import.meta.url),
    ...overrides,
  });
  return module.exports;
}

test("project APIs stay on root and mounted APIs include the current view token", async () => {
  const calls = [];
  const { request } = components({
    document: {
      getElementById: () => null,
      querySelector: (key) => ({
        content: key.includes("project-view") ? "generation" : "session",
      }),
    },
    location: { pathname: "/p/demo/" },
    fetch: async (path, init) => {
      calls.push({ path, init });
      return { ok: true, json: async () => ({}) };
    },
  });
  for (const path of [
    "projects",
    "projects/git",
    "projects/demo/duplicate",
    "projects/demo",
    "projects/preview",
    "defaults",
    "edits",
  ])
    await request(path);
  assert.deepEqual(
    calls.map((c) => c.path),
    [
      "/api/projects",
      "/api/projects/git",
      "/api/projects/demo/duplicate",
      "/api/projects/demo",
      "/api/projects/preview",
      "/p/demo/api/defaults",
      "/p/demo/api/edits",
    ],
  );
  for (const { init } of calls) {
    assert.equal(init.headers["X-Archscope-View"], "generation");
    assert.equal(init.headers["X-Archscope"], "session");
  }
});

test("dashboard rendering omits AWS account and remote addresses, distinguishes missing histories", () => {
  const { ProjectDashboard } = components();
  const html = renderToStaticMarkup(
    createElement(ProjectDashboard, {
      projects: [sample, second],
      active: "Store",
    }),
  );
  assert.match(html, /部分解析/);
  assert.match(html, /未解析/);
  assert.match(html, /履歴 2 件/);
  assert.match(html, /href="\/p\/Store\/"/);
  assert.doesNotMatch(html, /123456789012|github.com|NEVER_SEND/);
});

test("migration details stay collapsed and distinguish same-named records without secrets", () => {
  const { MigrationSummary } = components();
  assert.equal(renderToStaticMarkup(createElement(MigrationSummary)), "");
  const row = {
    id: "orders",
    original_id: "orders",
    environment: "company",
    runs: 2,
    layouts: 1,
    conflict: true,
  };
  const migration = {
    version: 1,
    backup: true,
    projects: [
      row,
      {
        ...row,
        id: "orders-2",
        environment: "personal",
        profile: "NEVER_SEND",
      },
    ],
  };
  const html = renderToStaticMarkup(
    createElement(MigrationSummary, { migration }),
  );
  assert.match(html, /旧会社/);
  assert.match(html, /旧個人/);
  assert.match(html, /orders-2/);
  assert.match(html, /同名登録/);
  assert.match(html, /復旧用コピーあり/);
  assert.doesNotMatch(html, /NEVER_SEND|<details[^>]* open/);
});

test("source and AWS controls clearly separate remote updates from local history viewing", () => {
  const { RepositoryEditor, PrimaryAwsFields } = components();
  const renderRepo = (row, gitlab = false) =>
    renderToStaticMarkup(
      createElement(RepositoryEditor, {
        row,
        gitlab,
        change: () => {},
        index: 0,
      }),
    );
  const local = renderRepo(
    editSource({
      id: "shop",
      path: "dir",
      url: "",
      branch: "main",
      commit: "",
    }),
  );
  assert.match(local, /未コミット/);
  assert.doesNotMatch(local, /社内 GitLab|空欄で最新/);
  const remote = renderRepo(editSource(archive), true);
  assert.match(remote, /非公開 GitHub/);
  assert.match(remote, /社内 GitLab/);
  assert.match(remote, /Git Credential Manager/);
  assert.match(remote, /コミット一覧を取得/);
  assert.doesNotMatch(remote, /NEVER_SEND|internal\/cache/);
  const target = renderToStaticMarkup(
    createElement(PrimaryAwsFields, {
      value: aws,
      onChange: () => {},
      probe: {},
    }),
  );
  assert.match(target, /初回と再解析で主対象だけを照合/);
  assert.match(target, /AWS 接続を確認/);
  assert.match(target, /AWS CLI の STS/);
  assert.match(target, /123456789012/);
  assert.match(target, /ap-northeast-1/);
});

test("only new, changed or newly enabled AWS targets require verification on save", () => {
  const a = {
    account: "123456789012",
    region: "ap-northeast-1",
    profile: "team",
    enabled: true,
  };
  const b = { ...a, profile: "second" };
  const off = { ...a, enabled: false };
  const indices = (...args) => awsChecksForSave(...args).map((c) => c.index);
  assert.deepEqual(indices(projectDraft().aws), []);
  assert.deepEqual(indices(a), [0]);
  assert.deepEqual(indices(off), [0]);
  assert.deepEqual(indices(off, a), []);
  assert.deepEqual(indices(a, off), [0]);
  assert.deepEqual(indices(a, a, [b], [b]), []);
  assert.deepEqual(indices(b, a, [b]), [0]);
  assert.deepEqual(indices(a, a, [b]), [1]);
  assert.deepEqual(indices(a, { ...a, region: "us-east-1" }), [0]);
  assert.deepEqual(indices(a, { ...a, account: "000000000000" }), [0]);
  assert.match(scopeError({ ...a, profile: "--debug" }), /プロファイル/);
});
