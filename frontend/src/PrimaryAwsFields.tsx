import { useState } from "react";
import type { PrimaryAws } from "./projectForm";

export function PrimaryAwsFields({
  value,
  visible = false,
  requireProfile = false,
  onChange,
}: {
  value: PrimaryAws;
  visible?: boolean;
  requireProfile?: boolean;
  onChange: (next: PrimaryAws) => void;
}) {
  const [show, setShow] = useState(false);
  return (
    <div className="primary-aws">
      <label className="inline">
        <input
          type="checkbox"
          checked={value.enabled}
          onChange={(e) => onChange({ ...value, enabled: e.target.checked })}
        />
        解析時に AWS と照合する
      </label>
      <p>
        有効にして保存すると、初回と再解析で主対象だけを照合します。今回だけローカル解析も選べます。
      </p>
      {!visible && !value.enabled && (
        <button
          type="button"
          aria-expanded={show}
          onClick={() => setShow(!show)}
        >
          {show
            ? "主対象を閉じる"
            : value.account || value.profile
              ? "保存する主対象を確認・変更"
              : "主対象を設定（任意）"}
        </button>
      )}
      {(visible || show || value.enabled) && (
        <>
          <div className="primary-aws-fields">
            <label>
              アカウント ID
              <input
                type="text"
                autoComplete="off"
                inputMode="numeric"
                placeholder="12桁"
                required={value.enabled || visible}
                value={value.account}
                onChange={(e) =>
                  onChange({ ...value, account: e.target.value })
                }
              />
            </label>
            <label>
              リージョン
              <input
                type="text"
                autoComplete="off"
                spellCheck={false}
                placeholder="ap-northeast-1"
                required={value.enabled || visible}
                value={value.region}
                onChange={(e) => onChange({ ...value, region: e.target.value })}
              />
            </label>
            <label>
              AWS プロファイル
              <input
                type="text"
                autoComplete="off"
                spellCheck={false}
                required={value.enabled || requireProfile}
                placeholder={
                  value.enabled || requireProfile ? "プロファイル名" : "任意"
                }
                value={value.profile}
                onChange={(e) =>
                  onChange({ ...value, profile: e.target.value })
                }
              />
            </label>
          </div>
          <p>
            {value.enabled &&
              "照合設定を有効にして保存するには3項目すべてが必要です。"}
            アクセスキーやトークンは入力しないでください。
          </p>
        </>
      )}
    </div>
  );
}
