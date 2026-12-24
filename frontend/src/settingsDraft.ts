import type { Defaults, Options } from "./settings";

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
  return (
    currentDraft(defaults, draft) ?? {
      ...initial,
      provider: defaults.providers[0],
      bedrock_region: defaults.region,
      bedrock_model: defaults.model,
      ...saved,
      region: saved?.region || defaults.region,
      profile: saved?.profile || "",
      additional:
        saved?.additional?.map((t) => ({
          ...t,
          profile: t.profile || "",
          mapping: {},
        })) ?? [],
      ai: false,
      mode: "local",
    }
  );
}

export function preferencesPath(revision?: string) {
  if (!revision || !/^[0-9a-f]{64}$/i.test(revision))
    throw Error(
      "保存済みの設定を確認できません。設定画面を開き直してください。",
    );
  return "preferences?revision=" + revision;
}
