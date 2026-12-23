"""Generate a self-contained local report from the public graph."""

import base64
import hashlib
import json
import subprocess
from html import escape


def report(data, dot):
    nodes = data["nodes"]
    ids = {key: f"n{i}" for i, key in enumerate(nodes)}
    lines = [
        "digraph G {",
        'graph [rankdir=LR, bgcolor="transparent", nodesep=.6, ranksep=.7, pad=.3];',
        'node [shape=box, style="rounded,filled", color="#98b4ca", fillcolor="#f1f7ff", fontname="Arial", fontcolor="#163650", margin="0.24,0.17"];',
        'edge [fontname="Arial", fontsize=11, color="#8396ab",fontcolor="#546982"];',
    ]
    delta = {x["node"] for x in data.get("comparison", []) if x["status"] == "changed"}
    rows = []
    for key, node in nodes.items():
        if key in delta:
            lines.append(f'{ids[key]} [fillcolor="#fff2da",color="#d68815",penwidth=2];')
        label = node["logical_id"] + "\\n" + node["type"]
        lines.append(
            f"{ids[key]} [label={json.dumps(label, ensure_ascii=False).replace(chr(92) * 2 + 'n', chr(92) + 'n')}];"
        )
        src = node["source"]
        rows.append(
            f"<tr><td>{escape(node['logical_id'])}</td><td>{escape(node['type'])}</td><td>{escape(src['template'])}:{src['line'] or '?'}</td></tr>"
        )
    for edge in data["edges"]:
        a, b = edge["source_id"], edge["target_id"]
        if (
            (edge["kind"] == "DEPENDENCY" and not data["nodes"].get(a, {}).get("input_type"))
            or edge["status"] == "inactive"
            or a not in ids
            or b not in ids
        ):
            continue
        label = edge["kind"] + (" ?" if edge["status"] == "conditional" else "")
        lines.append(f'{ids[a]} -> {ids[b]} [label=" {label} "];')
    evidence = []
    for op in data["code_operations"]:
        a, b = op["from"], op["to"]
        operation = op["operation"]
        lines.append(
            f'{ids[a]} -> {ids[b]} [label=" {operation} ", color="#008574", fontcolor="#007064",penwidth=2];'
        )
        src = op["source"]
        ref = data["references"][op["reference"]]["source"]
        evidence.append(
            f"<p><b>{operation}</b>　{escape(nodes[a]['logical_id'])} → {escape(nodes[b]['logical_id'])}　・　{escape(ref['template'])}:{ref['line']} → {escape(src['file'])}:{src['operation_line']}</p>"
        )
    for op in data.get("inferred", []):
        a, b = op["from"], op["to"]
        if not op.get("review_edge"):
            lines.append(f'{ids[a]} -> {ids[b]} [label=" {op["operation"]} ? ",style=dashed];')
        evidence.append(
            f"<p>推定　{escape(op['operation'])} ・ {escape(op['file'])}:{op['line']}</p>"
        )
    lines.append("}")
    proc = subprocess.run(
        [str(dot), "-Tsvg"],
        input="\n".join(lines).encode(),
        capture_output=True,
        timeout=30,
        check=True,
    )
    svg = proc.stdout.decode()
    svg = svg[svg.index("<svg") :]
    labels = {
        "present": "存在確認",
        "not_found": "指定IDなし",
        "changed": "設定変更",
        "unknown": "判定不能",
    }

    def detail(row):
        if row.get("instances"):
            return "<br>".join(
                f"{escape(i.get('id') or '—')} ・ {labels[i['status']]} {detail(i)}"
                for i in row["instances"]
            )
        return " / ".join(
            f"{escape(field)}: {escape(str(d['design']))} → {escape(str(d['actual']))}"
            for field, d in row["changes"].items()
        )

    comparison = "".join(
        f'<tr data-status="{x["status"]}"><td>{escape(nodes[x["node"]]["logical_id"])}</td><td><span class="{x["status"]}">{labels[x["status"]]}</span></td><td>{detail(x) or "—"}</td></tr>'
        for x in data.get("comparison", [])
    )
    warnings = "".join(
        f"<li>{escape(x['code'])}　{escape(x.get('scope', ''))}</li>" for x in data["diagnostics"]
    )
    source = (
        "保存済みスナップショット"
        if data.get("inventory", {}).get("source") == "snapshot"
        else "AWS API"
    )
    script = """
const query=document.querySelector("input");
function filter(){
  const term=query.value.toLowerCase().trim();
  const status=document.querySelector("select").value;
  for(const table of document.querySelectorAll("table")){
    let count=0;
    for(const row of table.tBodies[0].rows){
      row.hidden=!row.textContent.toLowerCase().includes(term) ||
        (row.dataset.status && status && row.dataset.status!==status);
      if(!row.hidden) count++;
    }
    table.nextElementSibling.hidden=!!count;
  }
}
query.oninput=filter;
document.querySelector("select").onchange=filter;
const svg=document.querySelector("svg");
const w=svg.getBoundingClientRect().width;
let scale=1;
for(const b of document.querySelectorAll("[data-zoom]")){
 b.onclick=()=>{
  scale=b.dataset.zoom==="0"?1:Math.max(.4,Math.min(3,scale+Number(b.dataset.zoom)));
  svg.style.width=(w*scale)+"px";svg.style.height="auto";
 };
}
"""
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    scope = data["metadata"]["scope"]
    return f"""<!doctype html><!-- ArchScope report -->
<html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';script-src 'sha256-{digest}'">
<title>ArchScope | {escape(scope["project"])}</title>
<style>
body{{margin:0;background:#f4f7fa;color:#1a324b;font:14px system-ui}}header{{background:#13273c;color:white;padding:16px 5%;display:flex;gap:20px;align-items:center}}strong{{font-size:22px;letter-spacing:-1px}}header strong{{color:#66e5c8}}main{{max-width:1200px;margin:auto;padding:20px 4%}}small{{margin-left:auto;color:#bdd4e2}}.bar{{display:flex;align-items:center;flex-wrap:wrap;gap:9px}}h2{{margin-right:auto;font-size:19px}}section{{background:white;border:1px solid #dae4ed;border-radius:14px;padding:18px;overflow:auto;margin:8px 0 22px}}#map{{background:radial-gradient(#d5e1eb .9px,transparent 1px) 0 0/18px 18px,white}}svg{{display:block;margin:auto}}b,.present{{color:#08796f}}td,th{{text-align:left;padding:12px;border-bottom:1px solid #e1e8ee}}table{{width:100%;border-collapse:collapse}}th{{color:#587087}}button,input,select{{border:1px solid #d8e1e9;background:white;color:inherit;padding:8px 12px;border-radius:8px}}button{{cursor:pointer}}button:hover,tr:hover{{background:#edf8f5}}span{{white-space:nowrap;background:#eff4fa;padding:4px 9px;border-radius:6px}}.changed,.not_found{{color:#98570c;background:#fff0ce}}details{{line-height:2}}.unknown{{color:#576e83}}
</style>
<header><strong>ArchScope</strong>{escape(scope["project"])}<small>{escape(scope.get("repository") or ", ".join(data["metadata"]["repositories"]))} / {escape(scope["environment"])}</small></header>
<main><div class="bar"><h2>構成図　{len(nodes)} リソース</h2><button data-zoom="-.2">−</button><button data-zoom="0">原寸</button><button data-zoom=".2">＋</button></div>
<section id="map">{svg}</section>
<b>緑の線</b>　コード上の操作　　灰色の線　構成上の関係　　<span class="changed">設定変更 {len(delta)} 件</span>
<h3>操作の根拠</h3><section>{"".join(evidence) or "検出なし"}<p>静的解析の結果です。通信実績は未確認です。</p></section>
<div class="bar"><h2>リソース一覧</h2><input type="search" placeholder="名前・種類・定義元で検索" aria-label="一覧を検索"></div>
<section><table><thead><tr><th>論理名</th><th>種類</th><th>定義元</th></tr></thead><tbody>{"".join(rows)}</tbody></table><p hidden>該当なし</p></section>
<div {"" if comparison else "hidden"}><div class="bar"><h2>AWS 構成照合 ・ {source}</h2><select aria-label="照合結果"><option value="">すべて</option>{"".join(f'<option value="{k}">{v}</option>' for k, v in labels.items())}</select></div>
<section><table><thead><tr><th>対象</th><th>判定</th><th>設計 → 取得値</th></tr></thead><tbody>{comparison}</tbody></table><p hidden>該当なし</p></section></div>
<details open><summary>診断 {len(data["diagnostics"])} 件</summary><ul>{warnings}</ul></details></main><script>{script}</script></html>"""
