import type { Diagnostic } from "./model";

export const importance = ["重要", "警告", "情報"] as const;
type Tier = (typeof importance)[number];
type Advice = [string, string, string];
const setup: Advice = [
  "設定を確認",
  "入力に依存する値や接続先が未確定です。",
  "指定した解析条件と変数の定義を照らし合わせ、必要な値を補って再解析してください。",
];
const limit: Advice = [
  "解析の制限",
  "対象の一部が解析結果に含まれていない可能性があります。",
  "対象を分割して再解析し、残る範囲は原本で確認してください。",
];
const source: Advice = [
  "入力を確認",
  "対象のカードや配下の接続が欠ける可能性があります。",
  "対象ファイルの形式、参照パス、読み取り権限を確認して再解析してください。",
];
const relation: Advice = [
  "参照を確認",
  "接続先や所属を確定できず、線や配置が不完全な可能性があります。",
  "参照元の定義と接続先候補を確認してください。別のリポジトリに定義がある場合は解析対象に含めます。",
];
const unsupported: Advice = [
  "未対応",
  "この定義から一部の関係を自動で抽出できません。",
  "原本で関係を確認し、必要な接続を構成図で補ってください。再実行だけでは解消しません。",
];
const cloud: Advice = [
  "取得範囲を確認",
  "取得できないリソースの不在や、設定の一致は判断できません。",
  "AWS 照合で対象のアカウント、リージョン、取得状況を確認してください。",
];
const ai: Advice = [
  "推定を確認",
  "推定による補完が未完了です。静的解析の結果は引き続き確認できます。",
  "AI 推定で調査の根拠と停止理由を確認し、必要に応じて設定を見直してください。",
];
const records: Advice = [
  "記録を確認",
  "この解析回には確認できない診断があります。",
  "欠けた内容を解消済みと扱わず、元の入力と条件で再解析してください。",
];

type Rule = [string, Advice, Tier?];
export const diagnosticRules: Record<string, Rule> = {
  ROOT_SKIPPED: ["解析できないルートがあります", source, "重要"],
  REPOSITORY_SKIPPED: ["リポジトリを解析できません", source, "重要"],
  REPOSITORY_EMPTY: [
    "解析対象が見つからないリポジトリがあります",
    source,
    "重要",
  ],
  INVALID_RESOURCE: ["不正なリソース定義があります", source, "重要"],
  IAC_SCAN_INCOMPLETE: ["フォルダーを探索できません", source, "重要"],
  IAC_FILE_SKIPPED: ["構成ファイルを読み取れません", source, "重要"],
  IAC_OMISSIONS_INCOMPLETE: [
    "除外されたファイルをすべて確認できません",
    records,
    "重要",
  ],
  DIAGNOSTIC_INVALID: ["保存された診断を読み取れません", records, "重要"],
  TF_DIAGNOSTICS_TRUNCATED: [
    "Terraform の診断を一部省略しました",
    limit,
    "重要",
  ],
  TF_MODULE_UNREACHABLE: [
    "モジュールの循環参照で解析できない範囲があります",
    [
      "入力を確認",
      source[1],
      "参照元と子モジュールの source を確認し、循環を解消してから全体を再解析してください。",
    ],
    "重要",
  ],
  TF_VARS_SKIPPED: ["Terraform の変数ファイルを読み取れません", source, "重要"],
  TERRAFORM_MODULE_UNAVAILABLE: [
    "ローカルモジュールを読み取れません",
    source,
    "重要",
  ],
  TERRAFORM_MODULE_PATH: ["モジュールのパスを確認できません", source, "重要"],
  TF_DEPENDENCY_SKIPPED: [
    "Terraform の依存関係を一部解析できません",
    source,
    "重要",
  ],
  TF_EXPRESSION_UNRESOLVED: ["Terraform の式を評価できません", setup],
  UNSUPPORTED_RESOURCE_TYPE: [
    "リソース種別が関係解析の対象外です",
    [
      "未対応",
      "リソースは一覧に残りますが、接続や配置が欠ける可能性があります。",
      unsupported[2],
    ],
  ],
  PARAMETER_MISSING: ["パラメータが未指定です", setup],
  REFERENCE_UNRESOLVED: ["参照先を特定できません", relation],
  CFN_DYNAMIC_UNRESOLVED: ["動的参照の参照先が不明です", relation],
  CFN_DYNAMIC_AMBIGUOUS: ["動的参照の候補が複数あります", relation],
  CFN_STARTUP_UNRESOLVED: ["起動処理の参照先が不明です", relation],
  CFN_STARTUP_AMBIGUOUS: ["起動処理の参照先が複数あります", relation],
  WORKFLOW_TARGET_UNRESOLVED: ["ワークフローの実行先が不明です", relation],
  NETWORK_RULE_OWNER_UNRESOLVED: [
    "ネットワーク規則の適用先が不明です",
    relation,
  ],
  NETWORK_RULE_LIMIT: ["ネットワーク規則の解析上限に達しました", limit],
  NETWORK_ROUTES_LIMIT: ["経路の解析上限に達しました", limit],
  APPLICATION_LIMIT: ["アプリケーションの経路解析が上限に達しました", limit],
  APPLICATION_INCOMPLETE: [
    "アプリケーションの一部を解析できません",
    [
      "入力を確認",
      "図に現れない呼び出し経路がある可能性があります。",
      "ソース解析の言語別の内訳で、失敗したファイルと除外理由を確認してください。",
    ],
  ],
  SOURCE_UNSUPPORTED: ["未対応の言語・拡張子があります", unsupported, "情報"],
  PHP_INCOMPLETE: ["PHP ファイルの解析が不完全です", source],
  PIPELINE_INCOMPLETE: ["設定ファイルの解析が不完全です", source],
  ENDPOINT_INCOMPLETE: ["エンドポイントの解析が不完全です", source],
  AWS_TARGET_FAILED: ["AWS の取得に失敗しました", cloud, "重要"],
  INCOMPLETE: ["AWS の取得範囲が不完全です", cloud],
  AWS_COVERAGE_MISSING: [
    "照合に必要な種別が未収集です",
    [
      "取得範囲を確認",
      cloud[1],
      "AWS 照合でこの種別の取得範囲を確認してください。未収集の種別は、取得したリソースが0件の場合と区別します。",
    ],
  ],
  AWS_MATCH_UNKNOWN: [
    "実リソースとの対応が未確定です",
    [
      "対応を確認",
      cloud[1],
      "AWS 照合で物理 ID、対応するスタック名や候補を確認してください。",
    ],
  ],
  AI_SETTINGS_INVALID: ["AI の設定を確認してください", ai],
  BEDROCK_SKIPPED: ["Bedrock の補助解析を完了できません", ai],
  OPENAI_SKIPPED: ["OpenAI の補助解析を完了できません", ai],
  CODEX_SKIPPED: ["Codex の補助解析を完了できません", ai],
  INVESTIGATION_STOPPED: ["AI 調査が停止しました", ai],
  INVESTIGATION_SOURCE_LIMIT: ["AI 調査の探索範囲が上限に達しました", limit],
  REVIEW_LIMIT: ["推定候補の確認上限に達しました", limit],
  AI_CONFLICT: ["推定候補が競合しています", ai, "情報"],
};
const expansion: Advice = [
  "入力を確認",
  "個別のインスタンスと接続の一部を確定できません。",
  "count、for_each や動的ブロックの反復対象と要素の型を確認してください。",
];
const expression: Advice = [
  "入力を確認",
  relation[1],
  "式の演算子、参照している値の型、条件分岐の両側を確認してください。",
];
const indexAdvice: Advice = [
  "入力を確認",
  relation[1],
  "参照先のリストの長さと添字、マップのキー、展開後のインスタンスを確認してください。",
];
export const reasons: Record<string, [string, Advice?]> = {
  size: ["ファイル容量の上限を超えています", limit],
  link: [
    "リンク先は安全のため読み取りません",
    [
      "入力を確認",
      source[1],
      "解析対象に含める場合は管理下の通常ファイルを指定してください。",
    ],
  ],
  encoding: [
    "文字コードを読み取れません",
    [
      "入力を確認",
      source[1],
      "対象ファイルの文字コードを確認し、UTF-8 の入力を使用してください。",
    ],
  ],
  read_error: ["ファイルを読み取れません"],
  invalid_template: [
    "テンプレートの構文や Resources の定義を確認してください",
    source,
  ],
  invalid_tfvars: [
    "変数ファイルの形式が不正です",
    [
      "入力を確認",
      source[1],
      "ファイルの拡張子と変数の代入式、JSON の構文を確認してください。",
    ],
  ],
  TemplateError: ["テンプレートの形式を確認してください"],
  missing_variable: ["変数の値が未指定です", setup],
  cycle: [
    "循環参照があります",
    [
      "入力を確認",
      relation[1],
      "変数やローカル値が互いを参照していないか確認してください。",
    ],
  ],
  unsupported_function: ["未対応の関数です", unsupported],
  expansion_limit: ["展開数の上限に達しました", limit],
  evaluation_limit: ["評価回数の上限に達しました", limit],
  missing_local: ["ローカル値が定義されていません", relation],
  missing_output: ["モジュールの出力が見つかりません", relation],
  missing_resource: ["参照先のリソース定義が見つかりません", relation],
  module_unavailable: ["モジュールを読み取れません", source],
  sensitive_variable: [
    "機密変数の値を解析から除外しました",
    [
      "機密情報の保護",
      relation[1],
      "秘密値は入力せず、参照先を手動で確認し、必要な関係だけを図に補ってください。",
    ],
  ],
  invalid_index: ["添字が範囲外、またはキーが存在しません", indexAdvice],
  missing_index: ["複数の要素から参照先が選ばれていません", indexAdvice],
  unknown_index: ["添字を確定できません", indexAdvice],
  unknown_key: ["キーを確定できません", indexAdvice],
  unknown_count: [
    "count の値が不正です",
    [
      "入力を確認",
      expansion[1],
      "count が 0 以上の整数になるか、条件式と型変換を確認してください。",
    ],
  ],
  conflicting_iteration: [
    "count と for_each が同時に指定されています",
    [
      "入力を確認",
      expansion[1],
      "同じブロックで使用する反復方法を一つにしてください。",
    ],
  ],
  unknown_collection: ["反復対象の型または要素が不明です", expansion],
  unresolved_instances: ["個々のインスタンスを確定できません", expansion],
  invalid_expression: ["式を評価できません", expression],
  unresolved_operand: ["演算に必要な値を確定できません", expression],
  unresolved_interpolation: [
    "文字列に埋め込まれた値を確定できません",
    expression,
  ],
  unresolved_symbol: [
    "識別子の参照先を解決できません",
    [
      "参照を確認",
      relation[1],
      "識別子の綴り、名前空間、定義されているモジュールを確認してください。",
    ],
  ],
  unknown_condition: ["条件式の結果が不明です", expression],
  unsupported_expression: ["未対応の式です", unsupported],
  invalid_iterator: ["反復対象を特定できません", expansion],
  account_mismatch: [
    "想定した AWS アカウントと一致しません",
    [
      "設定を確認",
      cloud[1],
      "設定したアカウントとプロファイルの認証先を確認してください。",
    ],
  ],
  cli_not_found: [
    "AWS CLI v2 が見つかりません",
    [
      "設定を確認",
      cloud[1],
      "この PC に AWS CLI v2 があるかと PATH を確認し、ArchScope を起動し直してください。",
    ],
  ],
  cli_failed: [
    "AWS CLI を実行できません",
    [
      "設定を確認",
      cloud[1],
      "この PC の AWS CLI v2 の実行権限とインストール状態を確認してください。",
    ],
  ],
  profile_not_found: [
    "この PC に指定のプロファイルがありません",
    [
      "設定を確認",
      cloud[1],
      "この PC の AWS CLI に登録されたプロファイル名を確認し、設定を修正してください。",
    ],
  ],
  sso_failed: [
    "SSO ログインが完了しませんでした",
    [
      "再試行",
      cloud[1],
      "AWS・AI 設定の「AWS 接続を確認」を押し、ブラウザーで指定したアカウントの認証を完了してください。",
    ],
  ],
  sso_required: ["SSO ログイン後の再確認に失敗しました", cloud],
  timeout: [
    "AWS 認証の待ち時間を超えました",
    [
      "再試行",
      cloud[1],
      "認証画面とネットワークを確認し、「AWS 接続を確認」でやり直してください。",
    ],
  ],
  invalid_target: ["AWS の確認先が不正です", cloud],
  sts_failed: ["STS で認証先を確認できません", cloud],
  permission_denied: [
    "読み取り権限が不足しています",
    [
      "権限を確認",
      cloud[1],
      "指定したプロファイルで対象 API を読み取れるか管理者に確認してください。",
    ],
  ],
  throttled: [
    "AWS の呼び出しが制限されました",
    ["再試行", cloud[1], "時間を置いて対象の再取得を行ってください。"],
  ],
  api_limit: ["API 呼び出しの上限に達しました"],
  invalid_response: ["応答を読み取れません"],
  connection: [
    "AWS に接続できません",
    [
      "接続を確認",
      cloud[1],
      "この PC のネットワーク、プロキシ、証明書の設定を確認してください。",
    ],
  ],
  api_error: ["API の呼び出しに失敗しました"],
  partial: ["一部のデータを取得できません"],
  scope_mismatch: ["対象の範囲が一致しません"],
  conflicting_items: ["取得したデータが競合しています"],
  unmapped: ["照合に使用できる識別子がありません"],
  ambiguous: ["候補から一意に特定できません"],
  unverified: ["取得結果からは確認できません"],
  unknown: ["取得範囲が不明です"],
};
function lookup<T>(items: Record<string, T>, key?: string) {
  return key && Object.hasOwn(items, key) ? items[key] : undefined;
}
export function explain(d: Diagnostic) {
  const code = d.code.replace(/^NESTED_/, "");
  const rule = lookup(diagnosticRules, code);
  const reason =
    code === "TF_MODULE_UNREACHABLE"
      ? undefined
      : code === "REFERENCE_UNRESOLVED" && d.reason === "unknown"
        ? (["参照先の情報が不足しています"] as [string])
        : lookup(reasons, d.reason);
  const fallback = code.includes("LIMIT")
    ? limit
    : /UNSUPPORTED|REMOTE_MODULE/.test(code)
      ? unsupported
      : /PARAMETER|VARIABLE|CONDITION/.test(code)
        ? setup
        : /TERRAFORM_(MODULE_PATH|MODULE_UNAVAILABLE|SYNTAX|SIZE)/.test(code)
          ? source
          : d.title
            ? relation
            : records;
  const [action, impact, remedy] = reason?.[1] ?? rule?.[1] ?? fallback;
  const severity: Tier =
    rule?.[2] ??
    (d.severity === "info" ? "情報" : d.severity === "error" ? "重要" : "警告");
  const title = rule?.[0] || d.title || "詳細を確認してください";
  return { title, action, impact, remedy, severity, reason: reason?.[0] };
}
