import type { Defaults, Options } from "./settings";

export const providers = {
  "": "未登録",
  codex: "Codex CLI",
  openai: "OpenAI API",
  bedrock: "Amazon Bedrock",
  mock: "モック",
};
export type Provider = Exclude<keyof typeof providers, "">;

export type ActiveSettings = {
  active_aws?: {
    account: string;
    region: string;
    profile: string;
    limit: number;
    cache_minutes: number;
  } | null;
  mcp_enabled?: boolean;
  settings_revision?: string;
  active_provider?: Provider | "";
};

export function ordinaryRun({
  settings_revision,
  active_provider,
  active_aws,
}: ActiveSettings) {
  // A legacy history response has no revision and cannot authorize saved AI.
  if (!settings_revision && !active_provider && !active_aws)
    return { mode: "local", ai: false };
  if (!settings_revision || !/^[0-9a-f]{64}$/i.test(settings_revision))
    throw Error("設定の版を確認できません。画面を再読み込みしてください。");
  return {
    use_saved: true,
    settings_revision,
    ...(active_aws ? { verify_on_run: true } : {}),
  };
}

type Rates = Pick<Options, "input_rate" | "output_rate">;
export type ModelRates = Map<string, Rates>;
export type SettingsDraft = {
  revision: string;
  options: Options;
  rates: ModelRates;
};

// Keep the role in sync with Options.check and investigate.intent. Ordinary
// runs never include the one-off investigation or instruction.
export function autoModel(o: Options) {
  if (o.ai && o.investigation) return "opus";
  if (o.ai && /要約|分類|概要|summary/i.test(o.instruction)) return "haiku";
  return "sonnet";
}

function priceKey(o: Options) {
  if (o.provider === "openai")
    return JSON.stringify([o.provider, o.openai_model]);
  if (o.provider !== "bedrock") return "";
  const model = o.auto_model ? o[autoModel(o)] : o.bedrock_model;
  return JSON.stringify([o.provider, o.bedrock_region, model]);
}

const noRates = { input_rate: "", output_rate: "" };

export function changeRates(
  current: Options,
  next: Options,
  rates: ModelRates,
) {
  if (current.provider !== next.provider) {
    rates.clear();
    return { ...next, ...noRates };
  }
  const from = priceKey(current);
  const to = priceKey(next);
  if (from === to) return next;
  const { input_rate, output_rate } = current;
  if (input_rate || output_rate) rates.set(from, { input_rate, output_rate });
  else rates.delete(from);
  return {
    ...next,
    ...(rates.get(to) ?? noRates),
    ...(current.bedrock_region !== next.bedrock_region
      ? { switch_input_rate: "", switch_output_rate: "" }
      : {}),
  };
}

export function settingsForSave(o: Options, rates: ModelRates) {
  if (o.provider !== "bedrock" || !o.auto_model || autoModel(o) === "sonnet")
    return o;
  const normal = priceKey({ ...o, ai: false });
  if (normal === priceKey(o)) return o;
  return { ...o, ...(rates.get(normal) ?? noRates) };
}

export function currentDraft(defaults: Defaults, draft?: SettingsDraft) {
  return defaults.settings_revision &&
    draft?.revision === defaults.settings_revision
    ? draft.options
    : undefined;
}

export function settingsOptions(
  defaults: Defaults,
  initial: Options,
  draft?: SettingsDraft,
): Options {
  const saved = defaults.saved;
  const provider =
    saved?.provider && defaults.providers.includes(saved.provider)
      ? saved.provider
      : "";
  const enabled = !!provider && saved?.ai_enabled === true;
  return (
    currentDraft(defaults, draft) ?? {
      ...initial,
      bedrock_region: defaults.region,
      bedrock_model: defaults.model,
      ...saved,
      provider,
      region: saved?.region || defaults.region,
      profile: saved?.profile || "",
      additional:
        saved?.additional?.map((t) => ({
          ...t,
          profile: t.profile || "",
          mapping: {},
        })) ?? [],
      ai: enabled,
      ai_enabled: enabled,
      mcp_enabled: saved?.mcp_enabled === true,
      mode: "local",
    }
  );
}

export function changeProvider(
  provider: Options["provider"],
): Partial<Options> {
  return {
    provider,
    ai: false,
    ai_enabled: false,
    investigation: false,
    focus: "",
    input_rate: "",
    output_rate: "",
  };
}

export function connectionError(
  options: Options,
  defaults: Defaults,
  action: "save" | "preview" | "probe",
) {
  if (
    defaults.environment === "unified" &&
    action === "preview" &&
    (options.mode === "inventory" || options.mode === "verify") &&
    [options, ...options.additional].some((t) => !t.profile.trim())
  )
    return "AWS の取得対象ごとにプロファイル名を指定してください。";
  if (
    action === "save"
      ? !options.ai_enabled
      : action === "preview" && !options.ai
  )
    return;
  if (!options.provider || !defaults.providers.includes(options.provider))
    return "利用できる AI プロバイダーを選択してください。";
  if (defaults.environment === "unified" && options.provider === "bedrock") {
    if (!options.bedrock_profile.trim() || !options.bedrock_region.trim())
      return "Bedrock のプロファイル名とリージョンを指定してください。";
    if (options.bedrock_endpoint == null)
      return "Bedrock の接続先を指定するか、リージョン標準を選択してください。";
  }
}

export function preferencesPath(revision?: string) {
  if (!revision || !/^[0-9a-f]{64}$/i.test(revision))
    throw Error(
      "保存済みの設定を確認できません。設定画面を開き直してください。",
    );
  return "preferences?revision=" + revision;
}

// Only the server resolves the persisted destination. Neither a draft nor a
// previous manual run can add targets, mappings or a provider to this request.
export async function analysisRequest(
  settings: ActiveSettings,
  localOnly: boolean,
  inputs: unknown,
  preview: (body: object) => Promise<{ preview_digest: string }>,
) {
  const body = {
    ...(localOnly ? { mode: "local", ai: false } : ordinaryRun(settings)),
    ...(inputs ? { cfn_inputs: inputs } : {}),
  };
  if (!settings.active_aws || localOnly) return body;
  const { preview_digest } = await preview(body);
  if (!/^[a-f0-9]{64}$/.test(preview_digest ?? ""))
    throw Error("照合前の確認に失敗しました。再実行してください。");
  return { ...body, preview_digest };
}
