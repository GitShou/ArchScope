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
  mcp_enabled?: boolean;
  settings_revision?: string;
  active_provider?: Provider | "";
};

export function ordinaryRun({
  settings_revision,
  active_provider,
}: ActiveSettings) {
  // A legacy history response has no revision and cannot authorize saved AI.
  if (!settings_revision && !active_provider)
    return { mode: "local", ai: false };
  if (!settings_revision || !/^[0-9a-f]{64}$/i.test(settings_revision))
    throw Error("設定の版を確認できません。画面を再読み込みしてください。");
  return { use_saved: true, settings_revision };
}

export type SettingsDraft = { revision: string; options: Options };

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
