// Exercise the actual list, preview and document request against a synthetic
// graph. All HTTP, including the response for the file download, is mocked.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const path = require("node:path");
const { chromium } = require("playwright");
const { button, card, errors, graph, screen } = require("./editBrowser.cjs");

const fixtures = {
  ...graph,
  nodes: {
    beta: { ...graph.nodes.two, id: "beta", logical_id: "Beta" },
    alpha: {
      ...graph.nodes.one,
      id: "alpha",
      logical_id: "Alpha",
      type: "AWS::Lambda::Function",
    },
  },
  edges: [
    {
      source_id: "alpha",
      target_id: "beta",
      kind: "DEPENDENCY",
      status: "confirmed",
    },
  ],
  comparison: [
    {
      node: "alpha",
      status: "changed",
      changes: { MemorySize: { design: 128, actual: 256 } },
    },
  ],
};

// Set ARCHSCOPE_BENCH_PYTHON to also pass the captured requests to the real
// writer. Compare decoded cells, not timestamped ZIP bytes or string indexes.
function checkWorkbooks(python, requests) {
  const readback = `
from io import BytesIO
import json, sys, zipfile
from xml.etree import ElementTree
sys.path.insert(0, "src")
from archscope.design_data import Document
from archscope.design_render import spreadsheet

def cells(data):
    with zipfile.ZipFile(BytesIO(spreadsheet(Document.model_validate(data)))) as book:
        strings = ["".join(e.itertext()) for e in ElementTree.fromstring(book.read("xl/sharedStrings.xml"))]
        def decode(cell):
            raw = cell.findtext("{*}v")
            return strings[int(raw)] if cell.get("t") == "s" else raw
        sheets = []
        for i in (1, 2, 3):
            root = ElementTree.fromstring(book.read(f"xl/worksheets/sheet{i}.xml"))
            rows = root.findall(".//{*}row")[3:]
            sheets.append([[decode(c) for c in row.findall("{*}c")] for row in rows])
        return sheets

print(json.dumps([cells(request) for request in json.load(sys.stdin)]))
`;
  const sheets = JSON.parse(
    execFileSync(python, ["-B", "-X", "utf8", "-c", readback], {
      cwd: path.resolve(__dirname, "../.."),
      encoding: "utf8",
      input: JSON.stringify(requests),
      windowsHide: true,
    }),
  );
  for (let i = 0; i < requests.length; i += 2) {
    const { level, diagrams } = requests[i];
    assert.deepEqual(sheets[i], sheets[i + 1], level);
    const [resources, links, changes] = sheets[i];
    const [first, second] = diagrams[0].nodes;
    assert.deepEqual(
      resources.map((r) => r.slice(1, 3)),
      [
        ["n1", first.name],
        ["n2", second.name],
      ],
    );
    assert.deepEqual(links[0].slice(1, 5), [
      "n1",
      first.name,
      "n2",
      second.name,
    ]);
    if (level === "local") {
      assert.deepEqual(changes[0].slice(1), [
        "n1",
        "Alpha",
        "1",
        "MemorySize",
        "128",
        "256",
      ]);
    } else assert.deepEqual(changes, []);
  }
  console.log("XLSX: all three sheets matched in 8 real in-memory workbooks");
}

async function check(browser) {
  const requests = [];
  const page = await screen(browser, false, fixtures, (route) => {
    const request = route.request();
    if (!request.url().endsWith("/documents")) return route.fallback();
    requests.push(request.postDataJSON());
    return route.fulfill({
      contentType: "application/octet-stream",
      body: "ok",
    });
  });
  await card(page, "Alpha").waitFor();
  await button(page.locator("nav"), "リソース一覧").click();
  const header = page.getByRole("columnheader", { name: /リソース名/ });
  const output = page.locator("details.download");
  const toggle = output.locator(":scope > summary");
  const first = page.locator(".resource-table tbody tr").first();
  async function save(level, direction) {
    await header.getByRole("button").click();
    assert.equal(await header.getAttribute("aria-sort"), direction);
    assert.match(
      await first.innerText(),
      direction === "ascending" ? /Alpha/ : /Beta/,
    );
    await toggle.click();
    await output.getByLabel("出力範囲").selectOption(level);
    const download = page.waitForEvent("download");
    await button(output, "Excel").click();
    await (await download).delete();
    const payload = requests.at(-1);
    assert.equal(payload.level, level);
    assert.equal(payload.format, "xlsx");
    const [sheet] = payload.diagrams;
    if (level !== "local") {
      const preview = JSON.parse(await output.locator("pre").textContent());
      assert.deepEqual(
        preview.nodes,
        sheet.nodes.map(({ id, name, type }) => ({ id, name, type })),
      );
      assert.deepEqual(preview.edges, sheet.edges);
    }
    await toggle.click();
    return sheet;
  }
  for (const [level, expected] of Object.entries({
    local: ["Alpha", "Beta"],
    team: ["Alpha", "Beta"],
    external: ["Lambda-1", "S3-2"],
    public: ["Lambda", "S3"],
  })) {
    const asc = await save(level, "ascending");
    const desc = await save(level, "descending");
    assert.deepEqual(desc, asc, level);
    assert.deepEqual(
      asc.nodes.map((n) => n.name),
      expected,
    );
    assert.deepEqual(
      asc.edges.map((e) => [e.from, e.to]),
      [["n1", "n2"]],
    );
    if (level === "local") {
      assert.equal(asc.nodes[0].changes[0].key, "MemorySize");
      assert.equal(asc.nodes[0].changes[0].actual, "256");
    } else {
      assert.ok(asc.nodes.every((n) => !("status" in n) && !("changes" in n)));
    }
  }
  assert.equal(requests.length, 8);
  assert.deepEqual(errors, []);
  await page.close();
  if (process.env.ARCHSCOPE_BENCH_PYTHON)
    checkWorkbooks(process.env.ARCHSCOPE_BENCH_PYTHON, requests);
  console.log(
    "Excel request and preview stable for both orders at all four sharing levels",
  );
}

async function checkVisibility(browser) {
  const page = await screen(browser, false, {
    ...graph,
    nodes: {
      one: { ...graph.nodes.one, stack_id: "A" },
      two: { ...graph.nodes.two, stack_id: "A" },
      three: { ...graph.nodes.three, stack_id: "B" },
      four: { ...graph.nodes.four, tf_instances: [{ id: "four0", index: 0 }] },
    },
    cfn: {
      A: { file: "first.yaml", fields: {} },
      B: { file: "second.yaml", fields: {} },
    },
  });
  const first = card(page, "one");
  const restore = button(page, "すべて再表示");
  async function hide() {
    await first.click();
    await button(page, "このカードを一時的に隠す").click();
    await restore.waitFor();
    await first.waitFor({ state: "detached" });
  }
  async function restored() {
    await first.waitFor();
    await restore.waitFor({ state: "detached" });
  }
  await hide();
  for (const [label, value] of [
    ["構成図の種類", "1"],
    ["構成図の詳細度", "2"],
    ["スタックを絞り込み", "A"],
  ]) {
    const picker = page.getByLabel(label, { exact: true });
    await picker.selectOption(value);
    assert.equal(await picker.inputValue(), value);
    await restore.waitFor();
    await card(page, "two").waitFor();
    assert.equal(await first.count(), 0);
  }
  await page.getByLabel("リポジトリ", { exact: true }).selectOption("main");
  await restored();
  await hide();
  await page.getByLabel("解析履歴", { exact: true }).selectOption("1");
  await restored();
  await hide();
  await page.getByLabel("TF 個別展開").check();
  await restored();
  await hide();
  await restore.click();
  await restored();
  assert.deepEqual(errors, []);
  await page.close();
  console.log(
    "Temporary visibility: 3 preserve, 3 clear and explicit restore passed",
  );
}

async function main() {
  const browser = await chromium.launch({
    channel: process.env.UI_BROWSER || "msedge",
    headless: true,
    args: ["--disable-background-networking", "--disable-component-update"],
  });
  try {
    await check(browser);
    await checkVisibility(browser);
  } finally {
    await browser.close();
  }
}
main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
