import { useRunLabel } from "./runNavigation";
import { useState } from "react";
import {
  coverage,
  sourceTotals,
  type Application,
  type Language,
  type SourceRepo,
} from "./sourceAnalysis";

function LanguageCells({ row }: { row: Omit<Language, "language"> }) {
  const { rate, supported, eligible } = coverage(row);
  return (
    <>
      <td>{row.total}</td>
      <td>{row.analyzed}</td>
      <td>{row.failed}</td>
      <td>{row.unsupported}</td>
      <td>{row.excluded}</td>
      <td>
        {rate}
        <small>
          （{supported} / {eligible}）
        </small>
      </td>
    </>
  );
}

function List({ items, title }: { items: string[]; title: string }) {
  const [limit, setLimit] = useState(20);
  return items.length ? (
    <details>
      <summary>
        {title}　{items.length} 件
      </summary>
      <ul>
        {items.slice(0, limit).map((item, i) => (
          <li key={i}>{item}</li>
        ))}
      </ul>
      {items.length > limit && (
        <button onClick={() => setLimit(limit + 50)}>続きを表示</button>
      )}
    </details>
  ) : null;
}

export function SourceOmissions({ repo }: { repo: SourceRepo }) {
  if (!repo.issue_counts)
    return repo.issues.length >= 100 ? (
      <p>この履歴には指摘の先頭100件までが記録されています。</p>
    ) : null;
  const omitted: string[] = [];
  for (const [category, label] of [
    ["failed", "失敗"],
    ["unsupported", "未対応"],
    ["excluded", "除外"],
    ["other", "その他"],
  ]) {
    const count =
      (repo.issue_counts[category] ?? 0) -
      repo.issues.filter((row) => row?.category === category).length;
    if (count > 0) omitted.push(label + " " + count + " 件");
  }
  return omitted.length ? (
    <p>ファイル名の記録を省略　{omitted.join(" ・ ")}</p>
  ) : null;
}

function Issues({ repo }: { repo: SourceRepo }) {
  const reasons = new Map<string, string[]>();
  for (const { reason, file } of repo.issues) {
    if (!reasons.has(reason)) reasons.set(reason, []);
    reasons.get(reason)!.push(file);
  }
  return (
    <div className="source-issues">
      <b>{repo.id}</b>
      <SourceOmissions repo={repo} />
      {repo.technologies.length > 0 && (
        <span>{repo.technologies.join(" ・ ")}</span>
      )}
      {!!repo.no_connections && (
        <p>
          解析成功のうち、接続を検出しなかったファイル　{repo.no_connections} 件
        </p>
      )}
      {[...reasons.entries()].map(([title, items]) => (
        <List key={title} title={title} items={items} />
      ))}
    </div>
  );
}

function Changes({ changes }: Pick<Application, "changes">) {
  const runLabel = useRunLabel();
  if (!changes) return <p>比較できる前回のソース解析はありません。</p>;
  const { previous, added, removed, unchanged, partial } = changes;
  return (
    <div className="source-changes">
      <div className="source-toolbar">
        <h3>前回（{runLabel(previous)}）からの接続の変化</h3>
        <span>
          追加 {added.length}　{partial ? "今回未検出" : "削除"}{" "}
          {removed.length}　継続 {unchanged}
        </span>
      </div>
      {partial && (
        <p className="source-note">
          部分解析を含みます。今回検出されなかった接続が削除されたとは限りません。
        </p>
      )}
      <List title="追加した接続" items={added} />
      <List
        title={partial ? "今回検出できなかった接続" : "削除された接続"}
        items={removed}
      />
    </div>
  );
}

export function SourceCoverage({ report }: { report: Application }) {
  const { repositories, technologies } = report;
  const totals = sourceTotals(repositories.flatMap((r) => r.languages));
  const { rate, supported, eligible } = coverage(totals);
  const empty = repositories.reduce((n, r) => n + r.no_connections, 0);
  return (
    <section className="source-overview" aria-label="ソースの解析状況">
      <dl className="source-metrics">
        <div>
          <dt>検出ファイル</dt>
          <dd>
            {totals.total}
            <small>{repositories.length} リポジトリ</small>
          </dd>
        </div>
        <div>
          <dt>対応率</dt>
          <dd>
            {rate}
            <small>
              {supported} / {eligible} 件
            </small>
          </dd>
        </div>
        <div>
          <dt>解析成功</dt>
          <dd>
            {totals.analyzed}
            <small>うち接続検出なし {empty} 件</small>
          </dd>
        </div>
        <div>
          <dt>失敗・未対応・除外</dt>
          <dd>
            {totals.failed} ・ {totals.unsupported} ・ {totals.excluded}
            <small>ファイル</small>
          </dd>
        </div>
      </dl>
      <p>
        対応率は、検出数から除外を引いた件数のうち、解析に成功または失敗したファイルの割合です。
      </p>
      {totals.total === 0 && (
        <p className="source-note">
          ソースを検出できませんでした。登録先と「診断」を確認してください。
        </p>
      )}
      {!!totals.total && !totals.analyzed && (
        <p className="source-note">
          解析に成功したファイルはありません。内訳と理由を確認してください。
        </p>
      )}
      {!!totals.analyzed && totals.analyzed === empty && (
        <p className="source-note">
          ソースは解析できましたが、接続を検出できませんでした。
        </p>
      )}
      {technologies.length > 0 && (
        <div className="source-tags">
          <h3>検出した技術</h3>
          {technologies.map((t) => (
            <span key={t}>{t}</span>
          ))}
        </div>
      )}
      {!!repositories.length && (
        <details className="source-breakdown">
          <summary>リポジトリ・言語別の内訳と理由</summary>
          <div className="source-scroll">
            <table>
              <thead>
                <tr>
                  {[
                    "リポジトリ",
                    "言語",
                    "検出",
                    "解析成功",
                    "失敗",
                    "未対応",
                    "除外",
                    "対応率",
                  ].map((label) => (
                    <th scope="col" key={label}>
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {repositories.flatMap((r) =>
                  (r.languages.length
                    ? r.languages
                    : [{ language: "検出なし", ...sourceTotals([]) }]
                  ).map((row) => (
                    <tr key={JSON.stringify([r.id, row.language])}>
                      <th scope="row">{r.id}</th>
                      <td>{row.language}</td>
                      <LanguageCells row={row} />
                    </tr>
                  )),
                )}
              </tbody>
              <tfoot>
                <tr>
                  <th colSpan={2} scope="row">
                    全リポジトリ
                  </th>
                  <LanguageCells row={totals} />
                </tr>
              </tfoot>
            </table>
          </div>
          {repositories
            .filter(
              (r) =>
                r.issues.length || r.no_connections || r.technologies.length,
            )
            .map((r) => (
              <Issues key={r.id} repo={r} />
            ))}
        </details>
      )}
      <Changes changes={report.changes} />
    </section>
  );
}
