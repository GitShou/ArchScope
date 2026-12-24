import type { Graph } from "./model";
import type { ModelStats } from "./investigation";

export function usageText(usage: NonNullable<Graph["ai_usage"]> | ModelStats) {
  const fields: string[] = [];
  const {
    usage_unknown,
    input_tokens,
    output_tokens,
    estimated_usd,
    reserved_usd,
  } = usage;
  const prefix = usage_unknown ? "取得済み分 " : "";
  if (usage_unknown) fields.push("使用量未取得の呼び出しがあります");
  if (
    input_tokens !== undefined &&
    output_tokens !== undefined &&
    (!usage_unknown || input_tokens || output_tokens)
  ) {
    fields.push(prefix + `入力 ${input_tokens} / 出力 ${output_tokens} tokens`);
  }
  if ("cache_hit" in usage && usage.cache_hit) fields.push("キャッシュ利用");
  else if (estimated_usd && (!usage_unknown || Number(estimated_usd) > 0))
    fields.push(prefix + "推定 USD " + estimated_usd);
  if (reserved_usd && Number(reserved_usd) > 0)
    fields.push("予算の予約を保持中 USD " + reserved_usd);
  return fields.join(" ・ ");
}
