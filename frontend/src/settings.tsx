import { planIds } from "./plan";
import { stackCaption, type StackSource } from "./stackLabels";
import {
  AwsCheckButton,
  AwsCheckProgress,
  PrimaryAwsFields,
  useProfileCheck,
} from "./PrimaryAwsFields";
import { scopeError } from "./projectForm";
import {
  providers,
  changeProvider,
  autoModel,
  changeRates,
  settingsForSave,
  connectionError,
  currentDraft,
  settingsOptions,
  preferencesPath,
  type ActiveSettings,
  type ModelRates,
  type Provider,
  type SettingsDraft,
} from "./settingsDraft";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  actionText,
  intentText,
  InvestigationPlan,
  ModelSchedule,
} from "./InvestigationPanel";
import {
  previewExecution,
  investigationTargets,
  switchOff,
  switchOptions,
  type Plan,
  type ScheduledModel,
} from "./investigation";
type Target = {
  account: string;
  region: string;
  profile: string;
  stacks?: Record<string, string>;
  plan?: Record<string, string>;
  mapping: Record<string, string>;
};
export type Options = {
  verify_on_run?: boolean;
  preview_digest?: string;
  provider: Provider | "";
  ai_enabled: boolean;
  mcp_enabled: boolean;
  codex_model: string;
  openai_model: string;
  ai_timeout: number;
  additional: Target[];
  mode: string;
  account: string;
  region: string;
  profile: string;
  monthly_usd: string;
  cache_minutes: number;
  limit: number;
  stacks?: Record<string, string>;
  plan?: Record<string, string>;
  mapping: Record<string, string>;
  review_relations?: boolean;
  investigation: boolean;
  instruction: string;
  rounds: number;
  switch_round: number;
  switch_model: string;
  switch_input_rate: string;
  switch_output_rate: string;
  auto_model: boolean;
  haiku: string;
  sonnet: string;
  opus: string;
  focus: string;
  ai: boolean;
  bedrock_profile: string;
  bedrock_count_tokens: boolean;
  bedrock_region: string;
  bedrock_endpoint?: string;
  bedrock_model: string;
  input_rate: string;
  output_rate: string;
  budget_usd: string;
};
type Preview = {
  preview_digest: string;
  stacks: string[];
  stack_sources?: Record<string, StackSource>;
  model?: string;
  intent: string[];
  nodes: Record<string, string>;
  endpoint: string | null;
  requests: { evidence_ids?: string[] }[];
  investigation?: Plan;
  model_schedule?: ScheduledModel[];
  diagnostics: number;
};
export type Defaults = {
  settings_revision: string;
  month_total?: string;
  saved?: Partial<Options>;
  environment: "unified" | "company" | "personal";
  providers: Provider[];
  region: string;
  model: string;
  endpoint: string;
  snapshot: boolean;
};
export async function response(
  path: string,
  method = "GET",
  payload?: unknown,
  signal?: AbortSignal,
): Promise<Response> {
  if (document.getElementById("archscope-snapshot"))
    throw Error("オフライン表示です");
  const prefix =
    path === "projects" || path.startsWith("projects/")
      ? "/"
      : location.pathname.match(/^\/p\/[a-zA-Z0-9_-]+\//)?.[0] || "/";
  const res = await fetch(prefix + "api/" + path, {
    method,
    signal,
    body: payload ? JSON.stringify(payload) : undefined,
    headers: {
      "Content-Type": "application/json",
      "X-Archscope-View":
        document.querySelector<HTMLMetaElement>("meta[name=project-view]")
          ?.content ?? "",
      "X-Archscope":
        document.querySelector<HTMLMetaElement>("meta[name=session]")!.content,
    },
  });
  if (!res.ok)
    throw Error(
      (await res.json().catch(() => null))?.detail ||
        `HTTP ${res.status}　ArchScopeの応答を取得できません。ローカルサーバーとプロキシを確認してください。`,
    );
  return res;
}
export async function request<T>(
  path: string,
  method = "GET",
  payload?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  return (await response(path, method, payload, signal)).json();
}
let draft: SettingsDraft | undefined;
export async function stackConnections() {
  const defaults = await request<Defaults>("defaults");
  const active = currentDraft(defaults, draft) ?? defaults.saved;
  return [active, ...(active?.additional ?? [])].map((t) => ({
    account: t?.account || "",
    region: t?.region || defaults.region,
    profile: t?.profile || "",
    stacks: t?.stacks || {},
    requireProfile: defaults.environment === "unified",
  }));
}

export function Settings({
  diagnostic,
  cfn,
  busy,
  job,
  cancel,
  start,
  onSaved,
  close,
}: {
  diagnostic?: { node: string; label: string };
  cfn: import("./cloudformation").Inputs;
  busy: boolean;
  job?: import("./runNavigation").Job;
  cancel: () => Promise<void>;
  start: (o: Options) => Promise<void>;
  onSaved: (settings: ActiveSettings) => void;
  close: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [defaults, setDefaults] = useState<Defaults>();
  const [o, set] = useState<Options>({
    provider: "",
    ai_enabled: false,
    mcp_enabled: false,
    codex_model: "",
    openai_model: "",
    ai_timeout: 300,
    mode: "local",
    verify_on_run: false,
    additional: [],
    account: "",
    region: "",
    profile: "",
    monthly_usd: "",
    cache_minutes: 0,
    limit: 1000,
    mapping: {},
    investigation: false,
    instruction: "",
    rounds: 5,
    ...switchOff,
    auto_model: false,
    haiku: "",
    sonnet: "",
    opus: "",
    focus: "",
    ai: false,
    bedrock_profile: "",
    bedrock_count_tokens: false,
    bedrock_region: "",
    bedrock_model: "",
    input_rate: "",
    output_rate: "",
    budget_usd: "1",
  });
  const [saved, savedMessage] = useState("");
  const rates = useRef<ModelRates>(new Map());
  const primary = {
    enabled: !!o.verify_on_run,
    account: o.account,
    profile: o.profile,
    region: o.region,
  };
  async function saveSettings() {
    if (!defaults) return;
    savedMessage("");
    const normal = settingsForSave(o, rates.current);
    const issue = scopeError(primary) || connectionError(o, defaults, "save");
    if (issue) {
      alert(issue);
      return;
    }
    if (
      normal !== o &&
      o.ai_enabled &&
      (!normal.input_rate || !normal.output_rate)
    ) {
      alert(
        "通常解析用の Sonnet の単価がありません。自律調査と要約・分類の追加指示を外して単価を指定してください。",
      );
      return;
    }
    wait("設定を保存中…");
    alert("");
    try {
      const path = preferencesPath(defaults.settings_revision);
      const verified = await profileCheck.beforeSave(
        primary,
        { ...defaults.saved, enabled: defaults.saved?.verify_on_run },
        normal.additional,
        defaults.saved?.additional,
      );
      const result = await request<{
        saved: true;
        settings_revision: string;
        active_aws: ActiveSettings["active_aws"];
      }>(path, "PUT", normal);
      setDefaults({
        ...defaults,
        saved: {
          ...defaults.saved,
          account: normal.account,
          region: normal.region,
          profile: normal.profile,
          additional: normal.additional,
          verify_on_run: normal.verify_on_run,
          provider: o.provider,
        },
        settings_revision: result.settings_revision,
      });
      onSaved({
        active_aws: result.active_aws ?? null,
        mcp_enabled: o.mcp_enabled,
        settings_revision: result.settings_revision,
        active_provider: o.ai_enabled ? o.provider : "",
      });
      savedMessage(
        o.ai_enabled
          ? "設定を保存しました。通常の解析では " +
              providers[o.provider] +
              " を使います。"
          : "設定を保存しました。通常の解析では AI を使いません。",
      );
      if (verified)
        savedMessage(
          (text) => text + " AWS 接続確認済み " + verified + " 件。",
        );
    } catch (e) {
      alert(e instanceof Error ? e.message : String(e));
    } finally {
      wait("");
    }
  }
  const [preview, show] = useState<Preview>();
  const [error, alert] = useState("");
  const [operation, wait] = useState("");
  const profileCheck = useProfileCheck(request, () => {
    alert("");
    savedMessage("");
  });
  const waiting = !!operation || !!profileCheck.checking;
  useEffect(() => {
    ref.current?.showModal();
    let live = true;
    request<Defaults>("defaults")
      .then((d) => {
        if (!live) return;
        if (draft && currentDraft(d, draft)) rates.current = draft.rates;
        setDefaults(d);
        set((x) => settingsOptions(d, x, draft));
      })
      .catch((e) => {
        if (live) alert(e.message);
      });
    return () => {
      live = false;
    };
  }, []);
  useEffect(() => {
    if (defaults)
      draft = {
        revision: defaults.settings_revision,
        options: o,
        rates: rates.current,
      };
  }, [o, defaults]);
  const running = busy && job?.status === "running";
  const stage = !running
    ? ""
    : job.cancelled
      ? "中断要求済み"
      : actionText(job.stage ?? "") +
        (job.round ? " ・ 第" + job.round + "回 / 最大" + o.rounds + "回" : "");
  function update(index: number, p: Partial<Target>) {
    set((prev) =>
      index === 0
        ? { ...prev, ...p }
        : {
            ...prev,
            additional: prev.additional.map((t, i) =>
              i === index - 1 ? { ...t, ...p } : t,
            ),
          },
    );
  }
  const live = o.mode === "inventory" || o.mode === "verify";
  const [check, checked] = useState("");
  const [checkError, setCheckError] = useState("");
  async function probe(httpsOnly = false) {
    if (!defaults) return;
    checked("");
    setCheckError("");
    const issue = connectionError(o, defaults, "probe");
    if (issue) {
      setCheckError(issue);
      return;
    }
    wait(httpsOnly ? "HTTPS 疎通を確認中…" : "接続を確認中…");
    alert("");
    try {
      const result = await request<{ message: string }>(
        httpsOnly ? "bedrock-https" : "provider-check",
        "POST",
        httpsOnly
          ? {
              ai: true,
              provider: "bedrock",
              bedrock_profile: o.bedrock_profile,
              bedrock_endpoint: o.bedrock_endpoint,
              bedrock_region: o.bedrock_region,
            }
          : {
              ...o,
              ai: true,
              instruction: o.ai ? o.instruction : "",
              mode: "offline",
              additional: [],
            },
      );
      checked(result.message);
    } catch (e) {
      setCheckError(e instanceof Error ? e.message : String(e));
    } finally {
      wait("");
    }
  }
  function patch(p: Partial<Options>) {
    if (
      "account" in p ||
      "region" in p ||
      "profile" in p ||
      "additional" in p ||
      "mode" in p
    )
      profileCheck.clear();
    checked("");
    setCheckError("");
    savedMessage("");
    set(changeRates(o, { ...o, ...p, ...switchOptions(o, p) }, rates.current));
    show(undefined);
    alert("");
  }
  function field(
    k: keyof Options,
    label: string,
    placeholder = "",
    numeric = false,
  ) {
    return (
      <label>
        {label}
        <input
          type={numeric ? "number" : "text"}
          min={numeric ? 0 : undefined}
          step="any"
          autoComplete="off"
          value={String(o[k])}
          placeholder={placeholder}
          onChange={(e) =>
            patch({
              ...(["account", "region", "profile"].includes(k)
                ? { mapping: {}, plan: {}, stacks: {} }
                : {}),
              [k]: ["limit", "rounds", "cache_minutes", "ai_timeout"].includes(
                k,
              )
                ? Number(e.target.value)
                : e.target.value,
            })
          }
        />
      </label>
    );
  }
  function changeTarget(
    index: number,
    key: "account" | "profile" | "region",
    value: string,
  ) {
    patch({
      additional: o.additional.map((t, j) =>
        index === j
          ? { ...t, [key]: value, mapping: {}, plan: {}, stacks: {} }
          : t,
      ),
    });
  }
  const focused = diagnostic ? { ...o, focus: diagnostic.node } : o;
  const needsPreview = (!!diagnostic || live || o.ai) && !preview;
  function previewStack(id: string) {
    const source = preview?.stack_sources?.[id];
    return source ? stackCaption(id, source) : id;
  }
  const targets = useMemo(
    () => investigationTargets(preview?.nodes ?? {}, preview?.investigation),
    [preview],
  );
  const { requests, noActions, localOnly, options } = previewExecution(
    focused,
    preview,
  );
  useEffect(() => {
    if (preview || error || busy) {
      const panel = ref.current;
      if (panel) panel.scrollTop = panel.scrollHeight;
    }
  }, [preview, error, busy]);
  async function inspect() {
    if (!defaults) return;
    show(undefined);
    if (diagnostic && (!o.ai || !o.investigation)) {
      alert(
        "「今回の実行で AI を使う」と「自律調査（単一対象）」を選択してください。",
      );
      return;
    }
    const issue = connectionError(o, defaults, "preview");
    if (issue) {
      alert(issue);
      return;
    }
    wait("プレビューを作成中…");
    alert("");
    try {
      const next = await request<Preview>("preview", "POST", {
        ...o,
        ...(diagnostic ? { focus: "" } : {}),
        cfn_inputs: cfn && Object.keys(cfn).length ? cfn : undefined,
        mode: o.mode === "verify" ? "inventory" : o.mode,
      });
      if (
        diagnostic &&
        (!next.investigation ||
          !investigationTargets(next.nodes, next.investigation).has(
            diagnostic.node,
          ))
      ) {
        alert(
          "現在の入力ではこの診断の対象を調査できません。入力と解析条件を確認してください。",
        );
        return;
      }
      if (
        !diagnostic &&
        o.focus &&
        !investigationTargets(next.nodes, next.investigation).has(o.focus)
      ) {
        set({ ...o, focus: "" });
        alert(
          "前回の調査対象が見つかりません。もう一度プレビューして対象を選び直してください。",
        );
        return;
      }
      show(next);
    } catch (e) {
      alert(String(e));
    } finally {
      wait("");
    }
  }
  return (
    <dialog
      className="settings"
      ref={ref}
      onCancel={(e) => {
        if (busy || waiting) e.preventDefault();
        else close();
      }}
    >
      <div className="heading">
        <h2>解析設定</h2>
        <button disabled={busy || waiting} onClick={close}>
          閉じる
        </button>
      </div>
      <fieldset disabled={!defaults || busy || waiting}>
        <p>
          接続先と通常の解析で使う設定は「設定を保存」で登録します。
          今回の取得方法・調査指示・照合用 ID は保存しません。
        </p>
        {diagnostic && (
          <div className="run-note">
            <b>診断からの調査対象　{diagnostic.label}</b>
            <p>
              現在の入力で対象を再確認します。AI
              の接続先を確認し、「今回の実行で AI
              を使う」と「自律調査（単一対象）」を選んでプレビューしてください。プレビュー時に外部への送信はありません。
            </p>
          </div>
        )}
        <h3>AWS 構成の取得</h3>
        <label>
          取得方法
          <select
            value={o.mode}
            onChange={(e) => patch({ mode: e.target.value })}
          >
            <option value="local">
              {defaults?.snapshot ? "起動時のスナップショット" : "ローカル解析"}
            </option>
            {defaults?.snapshot && (
              <option value="offline">ローカル解析のみ</option>
            )}
            <option value="inventory">AWS から一覧取得</option>
            <option value="verify">AWS と設計を照合</option>
          </select>
        </label>
        <PrimaryAwsFields
          value={primary}
          probe={profileCheck}
          visible={live}
          requireProfile={defaults?.environment === "unified" && live}
          onChange={(next) => {
            const changed =
              next.account !== o.account ||
              next.profile !== o.profile ||
              next.region !== o.region;
            patch({
              verify_on_run: next.enabled,
              account: next.account,
              profile: next.profile,
              region: next.region,
              ...(changed ? { mapping: {}, stacks: {}, plan: {} } : {}),
            });
          }}
        />
        {live && (
          <>
            <div className="pairs">
              {field(
                "cache_minutes",
                "AWS キャッシュ（分・0で無効、最大1440）",
                "",
                true,
              )}
              {field("limit", "API 呼び出し上限（1〜1000）", "", true)}
            </div>
            {o.additional.map((t, i) => (
              <section key={i} className="target">
                <b>対象 {i + 2}</b>
                <div className="pairs">
                  {(["account", "region", "profile"] as const).map((k, j) => (
                    <label key={k}>
                      {["アカウント ID", "リージョン", "AWS プロファイル"][j]}
                      <input
                        value={t[k]}
                        required={
                          k !== "profile" || defaults?.environment === "unified"
                        }
                        onChange={(e) => changeTarget(i, k, e.target.value)}
                      />
                    </label>
                  ))}
                </div>
                <AwsCheckButton target={t} index={i + 1} probe={profileCheck} />
                <button
                  onClick={() =>
                    patch({
                      additional: o.additional.filter((_, j) => i !== j),
                    })
                  }
                >
                  この対象を削除
                </button>
              </section>
            ))}
            <button
              disabled={o.additional.length >= 99}
              onClick={() =>
                patch({
                  additional: [
                    ...o.additional,
                    {
                      account: o.account,
                      region: "",
                      profile: o.profile,
                      mapping: {},
                    },
                  ],
                })
              }
            >
              ＋ AWS 対象を追加
            </button>
            <p>
              呼び出し上限は全対象の合計です。
              指定したアカウントとリージョンの構成情報を読み取り、履歴に保存します。
            </p>
          </>
        )}
        {o.mode === "verify" && (
          <p>
            物理IDの手入力を優先します。空欄の項目はスタック、Plan、明示名から照合します。タグは候補表示のみです。
          </p>
        )}
        <h3>AI による補助解析</h3>
        <label>
          AIプロバイダー
          <select
            value={o.provider}
            onChange={(e) =>
              patch(changeProvider(e.target.value as Options["provider"]))
            }
          >
            <option value="">未登録</option>
            {defaults?.providers.map((k) => (
              <option key={k} value={k}>
                {providers[k]}
              </option>
            ))}
          </select>
        </label>
        {defaults?.saved?.provider &&
          !defaults.providers.includes(defaults.saved.provider) && (
            <p role="alert">
              以前の接続先はこの環境で許可されていません。別の接続先への自動切替は行いません。
            </p>
          )}
        {o.provider && (
          <>
            <div className="connection-choice">
              <label className="inline">
                <input
                  type="checkbox"
                  checked={o.ai_enabled}
                  onChange={(e) =>
                    patch({
                      ai_enabled: e.target.checked,
                      ai: e.target.checked,
                      investigation: false,
                      focus: "",
                    })
                  }
                />{" "}
                通常の解析で {providers[o.provider]} を使う
              </label>
              <p>
                {o.ai_enabled
                  ? "保存後は「解析を実行」で毎回この接続先を使います。自律調査は含みません。"
                  : "保存しても通常の解析では AI を使いません。"}
              </p>
            </div>
            {o.provider === "bedrock" && (
              <>
                {" "}
                <div className="pairs">
                  {field(
                    "bedrock_profile",
                    "Bedrock プロファイル",
                    defaults?.environment === "unified"
                      ? "プロファイル名"
                      : "既定の認証情報",
                  )}
                  {field("bedrock_region", "Bedrock リージョン")}
                </div>
                {defaults?.environment === "unified" && (
                  <label className="inline">
                    <input
                      type="checkbox"
                      checked={o.bedrock_endpoint === ""}
                      onChange={(e) =>
                        patch({
                          bedrock_endpoint: e.target.checked ? "" : undefined,
                        })
                      }
                    />{" "}
                    Bedrock のリージョン標準エンドポイントを使う
                  </label>
                )}
                {(defaults?.environment !== "unified" ||
                  o.bedrock_endpoint !== "") && (
                  <label>
                    Runtime エンドポイント
                    {defaults?.environment !== "unified" && "（任意）"}
                    <input
                      autoComplete="off"
                      placeholder={defaults?.endpoint || "https://vpce-…"}
                      value={o.bedrock_endpoint ?? ""}
                      onChange={(e) =>
                        patch({ bedrock_endpoint: e.target.value || undefined })
                      }
                    />
                  </label>
                )}
                <p>
                  接続先　
                  {o.bedrock_endpoint?.trim() ||
                    defaults?.endpoint ||
                    (defaults?.environment === "unified" &&
                    o.bedrock_endpoint !== ""
                      ? "未指定"
                      : "リージョン標準")}
                  。指定先で失敗しても自動で切り替えません。
                </p>
              </>
            )}
            {o.provider === "codex" && (
              <>
                <p>
                  このPCのChatGPTログインを使用します。対象ファイルは渡さず、匿名化した情報をCodexに送信します。利用量はトークン数で表示します。
                </p>
                {field(
                  "codex_model",
                  "Codex モデル（任意）",
                  "CLI の既定モデル",
                )}
              </>
            )}
            {o.provider === "openai" && (
              <>
                <p>
                  サーバー側の OPENAI_API_KEY を使用します。ChatGPT
                  の契約とは別に課金されます。
                </p>
                {field("openai_model", "OpenAI モデル ID")}
              </>
            )}
            {o.provider === "mock" && (
              <p>AIへの送信はありません。推定候補を空で返します。</p>
            )}
            {(o.provider === "openai" || o.provider === "codex") &&
              field("ai_timeout", "1回のタイムアウト（5〜900秒）", "", true)}
            <label className="inline">
              <input
                type="checkbox"
                checked={o.ai}
                onChange={(e) =>
                  patch({
                    ai: e.target.checked,
                    investigation: false,
                    focus: "",
                  })
                }
              />{" "}
              今回の実行で AI を使う
            </label>
            {o.ai && (
              <>
                <label className="inline">
                  <input
                    type="checkbox"
                    checked={!!o.review_relations}
                    onChange={(e) =>
                      patch({ review_relations: e.target.checked })
                    }
                  />
                  条件付きIaC参照とPHPの動的接続も確認
                  {o.investigation && "（アプリの配置・接続候補を含む）"}
                </label>
                <label className="inline">
                  <input
                    type="checkbox"
                    checked={o.investigation}
                    onChange={(e) =>
                      patch({ investigation: e.target.checked, focus: "" })
                    }
                  />
                  自律調査（単一対象）
                </label>
                {field(
                  "instruction",
                  "追加指示（例　DBの接続経路を調べる、SDKの呼び出しを要約）",
                )}
                {o.investigation && (
                  <>
                    {field("rounds", "最大ラウンド数（1〜10）", "", true)}
                    {o.rounds === 1 && (
                      <p>
                        推定には根拠を確認した後のラウンドが必要です。1
                        ラウンドでは調査だけを行います。
                      </p>
                    )}
                    <label>
                      調査中のモデル切替（任意）
                      <select
                        value={o.switch_round}
                        onChange={(e) =>
                          patch({ switch_round: Number(e.target.value) })
                        }
                      >
                        <option value={0}>切り替えない</option>
                        {Array.from(
                          { length: Math.min(10, o.rounds) - 1 },
                          (_, i) => (
                            <option key={i} value={i + 2}>
                              第{i + 2}ラウンドから切り替える
                            </option>
                          ),
                        )}
                      </select>
                    </label>
                    {o.switch_round > 0 && (
                      <>
                        <p>
                          切替設定は今回の調査に使います。プロジェクトの保存対象には含まれません。
                        </p>
                        {field(
                          "switch_model",
                          "切替先モデル ID（" + providers[o.provider] + "）",
                          "初回とは異なるモデル ID",
                        )}
                        {(o.provider === "bedrock" ||
                          o.provider === "openai") && (
                          <>
                            <div className="pairs">
                              {field(
                                "switch_input_rate",
                                "切替後の入力 USD / 100万トークン",
                                "",
                                true,
                              )}
                              {field(
                                "switch_output_rate",
                                "切替後の出力 USD / 100万トークン",
                                "",
                                true,
                              )}
                            </div>
                            <p>
                              切替前後のモデルで実行予算と月額予算を共有します。切替後の単価も指定してください。
                            </p>
                          </>
                        )}
                      </>
                    )}
                    <p>
                      コードや設定の候補は最大32件です。指示は端末内で分類し、指示の原文、ファイル名や入力本文は送信しません。
                    </p>
                  </>
                )}
              </>
            )}
            {o.provider === "bedrock" && (
              <>
                {" "}
                <label className="inline">
                  <input
                    type="checkbox"
                    checked={o.auto_model}
                    onChange={(e) => patch({ auto_model: e.target.checked })}
                  />
                  Claude 5.5 を用途で自動選択
                </label>
                {o.auto_model ? (
                  <>
                    {field("haiku", "Haiku 5.5 ・分類と要約用 ID")}
                    {field("sonnet", "Sonnet 5.5 ・通常解析用 ID")}
                    {field("opus", "Opus 5.5 ・自律調査用 ID")}
                    <p>
                      現在の単価は{" "}
                      {autoModel(o) === "opus"
                        ? "Opus"
                        : autoModel(o) === "haiku"
                          ? "Haiku"
                          : "Sonnet"}{" "}
                      用です。 通常の解析には Sonnet の単価を保存します。
                    </p>
                  </>
                ) : (
                  field(
                    "bedrock_model",
                    "モデル ID または推論プロファイル ID",
                    "利用可能な Claude の ID",
                  )
                )}
              </>
            )}
            {(o.provider === "bedrock" || o.provider === "openai") && (
              <div className="pairs">
                {field("input_rate", "入力 USD / 100万トークン", "", true)}
                {field("output_rate", "出力 USD / 100万トークン", "", true)}
                {field(
                  "monthly_usd",
                  "月額推論予算 USD（空欄で上限なし）",
                  "",
                  true,
                )}
                <small>
                  今月の推定・予約額（UTC） {defaults?.month_total} USD
                </small>
                {field("budget_usd", "今回の推論予算 USD", "", true)}
              </div>
            )}
            {o.provider === "bedrock" && (
              <>
                <p>
                  {defaults?.environment === "unified"
                    ? "Bedrock 用プロファイルを指定してください。"
                    : "Bedrock プロファイルが空欄の場合は既定の認証情報を使用します。"}
                  AWS 構成取得用の指定は引き継ぎません。
                </p>
                <label className="inline">
                  <input
                    type="checkbox"
                    checked={o.bedrock_count_tokens}
                    onChange={(e) =>
                      patch({ bedrock_count_tokens: e.target.checked })
                    }
                  />
                  CountTokens を使用する（権限がある場合のみ）
                </label>
                <p>
                  {o.bedrock_count_tokens
                    ? "接続テストと推論前に CountTokens を使用します。失敗時は推論を停止します。"
                    : "接続テストでは認証情報の取得とHTTPS応答を確認します。推論権限は未確認です。解析前の費用はローカルで概算し、実行後は応答の使用量で計算します。予算は厳密な上限ではありません。"}
                  どちらのテストも推論は行いません。
                </p>
                <button type="button" onClick={() => probe(true)}>
                  HTTPS疎通確認
                </button>{" "}
              </>
            )}
            <button type="button" onClick={() => probe()}>
              {o.provider === "codex" ? "ログイン確認" : "接続テスト"}
            </button>
            {check && <p role="status">{check}</p>}
            {checkError && <p role="alert">{checkError}</p>}
            <p>
              {o.investigation
                ? "匿名IDと操作名、調査した箇所や構成の件数などを使います。"
                : "Python・PHP・JS・TS の未確定な SDK 操作や、選択した関係候補の匿名IDと操作名を使います。"}
            </p>
          </>
        )}
        <details className="mcp-settings">
          <summary>図の共有（MCP）{o.mcp_enabled && " ・ 設定あり"}</summary>
          <label className="inline">
            <input
              type="checkbox"
              checked={o.mcp_enabled}
              onChange={(e) => patch({ mcp_enabled: e.target.checked })}
            />{" "}
            このプロジェクトで MCP を使う設定を保存する
          </label>
          <p>
            システム構成図 Lv.2
            の「図を調整」で選択した範囲だけを、一時的に共有できます。保存だけでは共有は始まりません。
          </p>
        </details>
        {preview && (
          <section className="summary">
            <b>送信前の確認</b>
            <p>
              構成リソース {Object.keys(preview.nodes).length} 件 ・ 診断{" "}
              {preview.diagnostics} 件
            </p>
            {o.mode === "verify" &&
              [o, ...o.additional].map((target, index) => (
                <div key={index}>
                  <h3>
                    {target.account} / {target.region}
                  </h3>
                  {preview.stacks.map((s) => (
                    <label key={s}>
                      スタック名 ・ {previewStack(s)}
                      <input
                        placeholder="CloudFormation デプロイ名（任意）"
                        value={target.stacks?.[s] || ""}
                        onChange={(e) => {
                          const stacks = { ...target.stacks };
                          if (e.target.value.trim())
                            stacks[s] = e.target.value.trim();
                          else delete stacks[s];
                          update(index, { stacks });
                        }}
                      />
                    </label>
                  ))}
                  <label>
                    Terraform Plan JSON（任意）・ ID抽出{" "}
                    {Object.keys(target.plan || {}).length} 件
                    <input
                      type="file"
                      accept=".json"
                      onChange={async (e) => {
                        const file = e.currentTarget.files?.[0];
                        if (!file) return;
                        // The file is consumed locally; only the extracted IDs persist.
                        e.currentTarget.value = "";
                        update(index, { plan: {} });
                        alert("");
                        wait("Plan JSON を読み込み中…");
                        try {
                          const root = JSON.parse(await file.text())
                            .planned_values.root_module;
                          const plan = planIds(root);
                          update(index, { plan });
                          alert("");
                        } catch {
                          alert("Plan JSON を読み込めません");
                        } finally {
                          wait("");
                        }
                      }}
                    />
                  </label>
                  {!!Object.keys(target.plan ?? {}).length && (
                    <button
                      type="button"
                      onClick={() => update(index, { plan: {} })}
                    >
                      Plan の ID を解除
                    </button>
                  )}
                  {Object.entries(preview.nodes).map(([id, label]) => (
                    <label key={id}>
                      {label} ・ {previewStack(id.split("#")[0])}
                      <input
                        placeholder="物理 ID または ARN（空欄は自動）"
                        value={target.mapping[id] || ""}
                        onChange={(e) => {
                          const m = { ...target.mapping };
                          if (e.target.value.trim())
                            m[id] = e.target.value.trim();
                          else delete m[id];
                          update(index, { mapping: m });
                        }}
                      />
                    </label>
                  ))}
                </div>
              ))}
            {live && (
              <p>
                AWS　
                {[o, ...o.additional]
                  .map((t) => t.account + " / " + t.region)
                  .join("、")}{" "}
                ・ 合計最大 {o.limit} 回
              </p>
            )}
            {o.ai && (
              <>
                <p>
                  {providers[o.provider]}　
                  {!preview.model_schedule?.length && preview.model} ・{" "}
                  {intentText(preview.intent)} ・ {preview.endpoint} ・ 候補{" "}
                  {requests.length} 件
                </p>
                {!!preview.model_schedule?.length && (
                  <ModelSchedule rows={preview.model_schedule} />
                )}
                {o.investigation && (
                  <label>
                    調査対象
                    <select
                      value={focused.focus}
                      disabled={!!diagnostic}
                      onChange={(e) => set({ ...o, focus: e.target.value })}
                    >
                      <option value="">全候補</option>
                      {Array.from(targets, ([id, label]) => (
                        <option key={id} value={id}>
                          {label} ・ {previewStack(id.split("#")[0])}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {o.investigation && preview.investigation && (
                  <>
                    {o.mode === "verify" && (
                      <p>
                        ここではコードと設定の計画を表示します。実行時に AWS
                        と照合できた対象には、API
                        上限内で追加の読み取り調査が入る場合があります。
                      </p>
                    )}
                    <InvestigationPlan
                      data={preview.investigation}
                      target={focused.focus}
                      label={(id) => targets.get(id) || id}
                      preview
                    />
                  </>
                )}
                {requests.length ? (
                  <details open={!o.investigation}>
                    <summary>
                      匿名化した送信候補（{requests.length} 件）
                    </summary>
                    <pre>{JSON.stringify(requests, null, 2)}</pre>
                  </details>
                ) : (
                  <p>
                    {o.investigation && o.mode === "verify"
                      ? "コード候補なし。照合済みの対応リソースがあれば調査します。"
                      : "候補がないため推論しません。"}
                  </p>
                )}
              </>
            )}
          </section>
        )}
      </fieldset>
      {saved && <p role="status">{saved}</p>}
      {busy && (
        <div role="status">
          <button
            disabled={!running || job?.cancelled}
            onClick={() => cancel().catch(() => alert("中断できませんでした"))}
          >
            {o.investigation ? "AI調査を中断" : "解析を中断"}
          </button>
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      <div className="heading run-actions">
        {(o.ai || live || waiting || busy) && !error && (
          <div className="run-note" role="status">
            {profileCheck.checking ? (
              <AwsCheckProgress probe={profileCheck} />
            ) : busy ? (
              stage || "解析を開始しています…"
            ) : waiting ? (
              operation
            ) : needsPreview ? (
              "まず対象を確認してください。プレビュー時に外部への送信はありません。"
            ) : noActions || localOnly ? (
              <>
                {noActions
                  ? "調査候補は0件です。AI推論を行わず、調査対象がないことを履歴に記録します。"
                  : "AI候補は0件です。ローカル解析のみ実行できます。"}
                {!o.review_relations && (
                  <button
                    type="button"
                    onClick={() => patch({ review_relations: true })}
                  >
                    条件付きの関係・動的接続も確認する
                  </button>
                )}
              </>
            ) : o.investigation && o.mode === "verify" && !requests.length ? (
              "コード候補は0件です。AWSとの照合結果によってはAI推論を行います。"
            ) : o.ai ? (
              <>
                AI候補 {requests.length}{" "}
                件。送信内容を確認してから実行してください。
              </>
            ) : (
              "照会対象を確認してから実行してください。"
            )}
          </div>
        )}
        <button disabled={busy || waiting || !defaults} onClick={saveSettings}>
          設定を保存
        </button>
        <button
          className={needsPreview ? "primary" : ""}
          onClick={inspect}
          disabled={!defaults || busy || waiting}
        >
          プレビュー（通信なし）
        </button>
        {!needsPreview &&
          (!diagnostic ||
            (options.investigation &&
              options.ai &&
              options.focus === diagnostic.node &&
              targets.has(diagnostic.node))) && (
            <button
              className="primary"
              disabled={busy || waiting || !defaults}
              onClick={async () => {
                alert("");
                try {
                  await start(options);
                  if (defaults)
                    draft = {
                      revision: defaults.settings_revision,
                      options: { ...o, ...switchOff },
                      rates: rates.current,
                    };
                  close();
                } catch (e) {
                  alert(String(e));
                }
              }}
            >
              {busy
                ? "解析中…"
                : localOnly
                  ? "AIなしで解析を実行"
                  : noActions && !live
                    ? "推論せず調査結果を保存"
                    : live || o.ai
                      ? live
                        ? "AWS を利用して実行"
                        : providers[o.provider] + " で実行"
                      : "ローカル解析を実行"}
            </button>
          )}
      </div>
    </dialog>
  );
}
