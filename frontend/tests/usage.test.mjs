import test from "node:test";
import assert from "node:assert/strict";
import { usageText } from "../src/usage.ts";

test("unknown usage does not look like a zero-token, zero-cost response", () => {
  const unknown = {
    input_tokens: 0,
    output_tokens: 0,
    estimated_usd: "0",
    usage_unknown: true,
    reserved_usd: "0.012",
  };
  const text = usageText(unknown);
  assert.match(text, /使用量未取得/);
  assert.match(text, /予約.*0\.012/);
  assert.doesNotMatch(text, /0 tokens|推定 USD 0/);
  const partial = usageText({
    ...unknown,
    input_tokens: 12,
    output_tokens: 1024,
    estimated_usd: "0.00206",
  });
  assert.match(partial, /取得済み.*12.*1024.*0\.00206/);
  assert.match(partial, /予約.*0\.012/);
  assert.equal(usageText({ cache_hit: true }), "キャッシュ利用");
  assert.doesNotMatch(
    usageText({ input_tokens: 0, output_tokens: 0, estimated_usd: "0" }),
    /未取得|予約/,
  );
});
