import { useEffect, useRef, useState } from "react";
import { awsChecksForSave, scopeError, type PrimaryAws } from "./projectForm";

type Destination = Omit<PrimaryAws, "enabled">;
type CheckResult = { key: string; message: string; error: boolean };
const identity = (index: number, t: Destination) =>
  JSON.stringify([index, t.account, t.region, t.profile]);

// One check per dialog. Never persist a result or attach it to a changed
// destination, even if a late response arrives after an aborted request.
export function useProfileCheck(
  post: typeof import("./settings").request,
  onStart: () => void,
) {
  const pending = useRef<AbortController | null>(null);
  const [checking, setChecking] = useState("");
  const [result, setResult] = useState<CheckResult>();
  useEffect(() => {
    const abort = () => pending.current?.abort();
    window.addEventListener("pagehide", abort);
    return () => {
      window.removeEventListener("pagehide", abort);
      abort();
      pending.current = null;
    };
  }, []);

  async function check(index: number, target: Destination) {
    if (pending.current) return "別の AWS 接続確認が進行中です。";
    const key = identity(index, target);
    onStart();
    setResult(undefined);
    const issue = scopeError({ ...target, enabled: true });
    if (issue) {
      setResult({ key, message: issue, error: true });
      return issue;
    }
    const controller = new AbortController();
    pending.current = controller;
    setChecking(key);
    const aborted = "AWS の接続確認を中断しました。";
    try {
      const response = await post<{ message: string; renewed: boolean }>(
        "aws/profile-check",
        "POST",
        {
          account: target.account.trim(),
          region: target.region.trim(),
          profile: target.profile.trim(),
        },
        controller.signal,
      );
      if (
        typeof response.message !== "string" ||
        !response.message ||
        typeof response.renewed !== "boolean"
      )
        throw Error("AWS の接続確認結果を受け取れませんでした。");
      if (controller.signal.aborted) return aborted;
      setResult({ key, message: response.message, error: false });
      return;
    } catch (e) {
      if (controller.signal.aborted) return aborted;
      const message =
        e instanceof Error && e.message
          ? e.message
          : "AWS の接続を確認できませんでした。";
      setResult({ key, error: true, message });
      return message;
    } finally {
      if (pending.current === controller) {
        if (controller.signal.aborted)
          setResult({
            key,
            error: false,
            message: aborted,
          });
        setChecking("");
        pending.current = null;
      }
    }
  }
  async function beforeSave(...args: Parameters<typeof awsChecksForSave>) {
    const checks = awsChecksForSave(...args);
    for (const { index, target } of checks) {
      const message = await check(index, target);
      if (message !== undefined) {
        const label = index ? "対象 " + (index + 1) : "主対象";
        throw Error(label + "の設定は保存していません。" + message);
      }
    }
    return checks.length;
  }
  return {
    beforeSave,
    checking,
    result,
    check,
    clear: () => setResult(undefined),
    cancel: () => pending.current?.abort(),
  };
}

type Check = ReturnType<typeof useProfileCheck>;

export function AwsCheckProgress({ probe }: { probe: Check }) {
  return (
    <>
      <span role="status">
        AWS 接続を確認中です。SSO
        の認証画面が開いた場合は、接続先を確認してブラウザーで承認してください。
      </span>
      <button type="button" onClick={probe.cancel}>
        接続確認を中断
      </button>
    </>
  );
}

export function AwsCheckButton({
  target,
  probe,
  index = 0,
  disabled,
}: {
  target: Destination;
  probe: Check;
  index?: number;
  disabled?: boolean;
}) {
  const key = identity(index, target);
  const result = probe.result?.key === key ? probe.result : undefined;
  return (
    <div className="aws-profile-check">
      <button
        type="button"
        disabled={disabled || !!probe.checking}
        onClick={() => probe.check(index, target)}
      >
        {probe.checking === key ? "AWS 接続を確認中…" : "AWS 接続を確認"}
      </button>
      {result && (
        <span role={result.error ? "alert" : "status"}>{result.message}</span>
      )}
    </div>
  );
}

export function PrimaryAwsFields({
  value,
  visible = false,
  requireProfile = false,
  onChange,
  probe,
  disabled,
}: {
  value: PrimaryAws;
  visible?: boolean;
  requireProfile?: boolean;
  onChange: (next: PrimaryAws) => void;
  probe: Check;
  disabled?: boolean;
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
          <AwsCheckButton target={value} probe={probe} disabled={disabled} />
          <p>
            3項目を揃えて新規保存・変更するとき、手動確認時、照合前に AWS CLI の
            STS で接続先を確認します。確認に失敗すると保存されません。SSO
            の有効期限が切れている場合はブラウザーでの承認後に再確認します。 AWS
            CLI による認証の呼び出しは構成取得の API 上限に含みません。
          </p>
        </>
      )}
    </div>
  );
}
