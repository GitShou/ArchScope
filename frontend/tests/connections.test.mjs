import test from "node:test";
import assert from "node:assert/strict";
import {
  changeProvider,
  connectionError,
  ordinaryRun,
  analysisRequest,
  settingsOptions,
} from "../src/settingsDraft.ts";

const revision = "a".repeat(64);
const defaults = {
  environment: "unified",
  settings_revision: revision,
  providers: ["bedrock", "codex", "openai", "mock"],
  region: "",
  model: "",
  endpoint: "",
};
const initial = { bedrock_profile: "", profile: "" };

test("unknown, inactive and previously allowed providers cannot enable AI implicitly", () => {
  const fresh = settingsOptions(defaults, initial);
  assert.equal(fresh.provider, "");
  assert.equal(fresh.ai, false);
  assert.equal(fresh.bedrock_region, "");
  assert.equal(fresh.bedrock_endpoint, undefined);
  const prior = { provider: "codex", ai: true, mode: "verify" };
  const migrated = settingsOptions({ ...defaults, saved: prior }, initial);
  assert.equal(migrated.provider, "codex");
  assert.equal(migrated.ai, false);
  assert.equal(migrated.mode, "local");
  const restricted = settingsOptions(
    {
      ...defaults,
      providers: ["bedrock", "mock"],
      saved: { ...prior, ai_enabled: true },
    },
    initial,
  );
  assert.equal(restricted.provider, "");
  assert.equal(restricted.ai_enabled, false);
});

test("project switch drops the old draft and cannot turn MCP settings into AI or AWS use", () => {
  const saved = { provider: "mock", ai_enabled: true, mcp_enabled: true };
  const active = settingsOptions({ ...defaults, saved }, initial);
  assert.equal(active.ai, true);
  assert.equal(active.provider, "mock");
  assert.equal(active.mcp_enabled, true);
  const next = settingsOptions(
    {
      ...defaults,
      settings_revision: "b".repeat(64),
      saved: { mcp_enabled: true },
    },
    initial,
    { revision, options: { ...active, mode: "verify", profile: "old" } },
  );
  assert.equal(next.ai, false);
  assert.equal(next.provider, "");
  assert.equal(next.profile, "");
  assert.equal(next.mode, "local");
  const switched = { ...active, ...changeProvider("openai") };
  assert.equal(switched.ai_enabled, false);
  assert.equal(switched.ai, false);
  assert.equal(switched.input_rate, "");
  assert.equal(switched.mcp_enabled, true);
});

test("standard Bedrock must be selected explicitly and is independent from AWS inventory", () => {
  const o = {
    ...settingsOptions(defaults, initial),
    provider: "bedrock",
    profile: "main",
    ai_enabled: true,
  };
  assert.match(connectionError(o, defaults, "save"), /Bedrock/);
  const registered = {
    ...o,
    bedrock_region: "ap-northeast-1",
    bedrock_profile: "assist",
  };
  assert.match(connectionError(registered, defaults, "probe"), /接続先/);
  assert.equal(
    connectionError({ ...registered, ai_enabled: false }, defaults, "save"),
    undefined,
  );
  assert.equal(connectionError(registered, defaults, "preview"), undefined);
  assert.match(
    connectionError({ ...registered, ai: true }, defaults, "preview"),
    /接続先/,
  );
  assert.equal(
    connectionError({ ...registered, bedrock_endpoint: "" }, defaults, "save"),
    undefined,
  );
  const live = { ...registered, mode: "verify", additional: [{ profile: "" }] };
  assert.match(connectionError(live, defaults, "preview"), /AWS/);
  assert.equal(
    connectionError(live, { ...defaults, environment: "company" }, "preview"),
    undefined,
  );
});

test("ordinary jobs bind the displayed settings version and never replay one-off options", () => {
  const current = {
    settings_revision: revision,
    active_provider: "mock",
    mode: "verify",
    investigation: true,
  };
  assert.deepEqual(ordinaryRun(current), {
    use_saved: true,
    settings_revision: revision,
  });
  assert.deepEqual(ordinaryRun({}), { mode: "local", ai: false });
  assert.throws(() => ordinaryRun({ active_provider: "codex" }), /再読み込み/);
  assert.throws(
    () => ordinaryRun({ ...current, settings_revision: "bad" }),
    /再読み込み/,
  );
});

test("only the displayed project and input revision can request automatic verification", async () => {
  const live = {
    settings_revision: revision,
    active_provider: "mock",
    active_aws: {
      account: "123456789012",
      region: "ap-northeast-1",
      profile: "my-role",
      limit: 20,
      cache_minutes: 5,
    },
    additional: [{ account: "secret" }],
  };
  const cfn = { stack: { parameters: { Environment: "test" } } };
  let requests = 0;
  const preview = async (body) => {
    requests++;
    assert.deepEqual(body, {
      settings_revision: revision,
      use_saved: true,
      verify_on_run: true,
      cfn_inputs: cfn,
    });
    return { preview_digest: "c".repeat(64) };
  };
  assert.deepEqual(await analysisRequest(live, true, cfn, preview), {
    mode: "local",
    ai: false,
    cfn_inputs: cfn,
  });
  assert.deepEqual(
    await analysisRequest(
      { ...live, active_aws: null },
      false,
      undefined,
      preview,
    ),
    { settings_revision: revision, use_saved: true },
  );
  assert.equal(requests, 0);
  assert.deepEqual(await analysisRequest(live, false, cfn, preview), {
    settings_revision: revision,
    use_saved: true,
    verify_on_run: true,
    cfn_inputs: cfn,
    preview_digest: "c".repeat(64),
  });
  assert.equal(requests, 1);
  await assert.rejects(
    analysisRequest(live, false, undefined, async () => ({
      preview_digest: "",
    })),
    /照合前/,
  );
  assert.throws(
    () => ordinaryRun({ active_aws: live.active_aws }),
    /再読み込み/,
  );
});
