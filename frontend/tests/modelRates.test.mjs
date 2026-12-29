import test from "node:test";
import assert from "node:assert/strict";
import {
  autoModel,
  changeRates,
  changeProvider,
  currentDraft,
  settingsForSave,
} from "../src/settingsDraft.ts";

const saved = {
  provider: "bedrock",
  ai: true,
  ai_enabled: true,
  auto_model: true,
  sonnet: "normal",
  opus: "investigation",
  haiku: "summary",
  bedrock_region: "ap-northeast-1",
  input_rate: "2",
  output_rate: "5",
  instruction: "",
  investigation: false,
  budget_usd: "4",
};

test("one-off investigation and summary prices never replace ordinary Sonnet prices", () => {
  const rates = new Map();
  let o = saved;
  function change(patch) {
    o = changeRates(o, { ...o, ...patch }, rates);
  }
  change({ investigation: true });
  assert.equal(autoModel(o), "opus");
  assert.equal(o.input_rate, "");
  assert.equal(o.output_rate, "");
  change({ input_rate: "8", output_rate: "9", instruction: "分類" });
  assert.equal(o.input_rate, "8");
  assert.equal(settingsForSave(o, rates).input_rate, "2");
  assert.equal(settingsForSave(o, rates).output_rate, "5");
  change({ investigation: false });
  assert.equal(autoModel(o), "haiku");
  assert.equal(o.input_rate, "");
  change({ input_rate: "1", output_rate: "3", instruction: "SUMMARY" });
  assert.equal(o.input_rate, "1");
  assert.equal(settingsForSave(o, rates).input_rate, "2");
  change({ instruction: "SDK 接続を調査" });
  assert.deepEqual(o, { ...saved, instruction: "SDK 接続を調査" });
  assert.deepEqual(settingsForSave(o, rates), o);
  change({ investigation: true });
  assert.equal(o.output_rate, "9");
  change({ investigation: false, instruction: "要約" });
  assert.equal(o.output_rate, "3");
  change({ ai: false });
  assert.equal(o.output_rate, "5");
});

test("only matching model and region restore prices, including after reopening the draft", () => {
  const rates = new Map();
  const o = changeRates(saved, { ...saved, investigation: true }, rates);
  const draft = {
    revision: "rev",
    options: { ...o, input_rate: "8", output_rate: "9" },
    rates,
  };
  assert.equal(currentDraft({ settings_revision: "new" }, draft), undefined);
  const current = currentDraft({ settings_revision: "rev" }, draft);
  assert.equal(settingsForSave(current, rates).output_rate, "5");
  const changed = { ...current, sonnet: "new-normal" };
  assert.equal(settingsForSave(changed, rates).output_rate, "");
  const region = changeRates(
    current,
    {
      ...current,
      bedrock_region: "us-east-1",
      switch_input_rate: "6",
      switch_output_rate: "7",
    },
    rates,
  );
  assert.equal(region.input_rate, "");
  assert.equal(region.switch_input_rate, "");
  assert.equal(region.switch_output_rate, "");
  assert.equal(settingsForSave(region, rates).output_rate, "");
  assert.equal(region.budget_usd, "4");
  assert.equal(
    changeRates(
      region,
      { ...region, bedrock_region: saved.bedrock_region },
      rates,
    ).output_rate,
    "9",
  );
});

test("manual Bedrock and OpenAI edits clear stale rates, preserving valid unrelated input", () => {
  for (const provider of ["bedrock", "openai"]) {
    const model = provider + "_model";
    const rates = new Map();
    const current = {
      ...saved,
      provider,
      auto_model: false,
      [model]: "manual",
    };
    const unchanged = changeRates(
      current,
      { ...current, instruction: "要約" },
      rates,
    );
    assert.equal(unchanged.output_rate, "5");
    const changed = changeRates(
      current,
      { ...current, [model]: "another" },
      rates,
    );
    assert.equal(changed.input_rate, "");
    assert.equal(changed.output_rate, "");
    assert.equal(changeRates(changed, current, rates).output_rate, "5");
    const switched = changeRates(
      current,
      { ...current, ...changeProvider("mock") },
      rates,
    );
    assert.equal(switched.input_rate, "");
    assert.equal(rates.size, 0);
  }
});
