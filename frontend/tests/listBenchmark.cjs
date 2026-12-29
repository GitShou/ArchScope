// Optional isolated browser comparison. Pass the path to an older frontend
// directory (including its dependencies) to measure that version instead.
// Renders the real lists. The diagram renderer is intentionally omitted.
const { chromium } = require("playwright");
const { buildSync } = require("esbuild");
const assert = require("node:assert/strict");
const { resolve } = require("node:path");

const entry = `
import {useState} from "react";
import {createRoot} from "react-dom/client";
import {ResourceTools,ResourceTable} from "./src/ResourceList";
import {ConnectionExplorer} from "./src/ConnectionExplorer";
import {filterResources,noFilter} from "./src/resourceFilter";
import {defaultResourceSort,sortResources} from "./src/resourceSort";
import "./src/style.css";
import "./src/diagramWorkspace.css";
const root = createRoot(document.getElementById("root"));
window.show = (mode, count) => {
  const nodes = Array.from({length:count},(_,i)=>({
    id:"n"+i,logical_id:"Card"+String(i).padStart(5,"0"),
    type:"AWS::EC2::Instance",repository:"sample",state:"true",
  }));
  const stackLabels = new Map();
  function Table(){
    const [filter,change] = useState(noFilter);
    const [sort,onSort] = useState(defaultResourceSort);
    const [selected,pick] = useState("n0");
    const props={nodes,filter,stackLabels,change,sort};
    return <><ResourceTools {...props}/><main><ResourceTable {...props}
        onSort={onSort} selected={selected} pick={pick}
        rows={sortResources(filterResources(nodes,filter),sort)}/></main></>;
  }
  if(mode==="resources") {
    root.render(<Table/>);
    return;
  }
  const graph = {nodes:Object.fromEntries(nodes.map(n=>[n.id,n]))};
  const sharedLinks = nodes.slice(1).map(n=>({a:"n0",b:n.id,label:"traffic"}));
  root.render(<ConnectionExplorer graph={graph} root="n0" stackLabels={stackLabels}
      edit={{}} sharedLinks={sharedLinks} sort={defaultResourceSort} render={()=>null}/>);
};
`;

async function run(browser, outputs, mode, count, repeats) {
  const page = await browser.newPage({
    viewport: { width: 1440, height: 900 },
  });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route(/^https?:/, (route) => route.abort());
  await page.setContent(
    '<!doctype html><html lang="ja"><meta charset="utf-8"><body><div id="root"></div></body></html>',
  );
  for (const file of outputs) {
    if (file.path.endsWith(".css"))
      await page.addStyleTag({ content: file.text });
    else await page.addScriptTag({ content: file.text });
  }
  const list = mode === "resources";
  const row = list
    ? ".resource-table tbody button"
    : ".connection-items button";
  const input = list
    ? ".resource-search input"
    : ".connection-explorer input[type=search]";
  const last = "Card" + String(count - 1).padStart(5, "0");
  // Time the React commit and two frames. Count visible and offscreen items
  // after the timing, so the measuring loop doesn't scan every row per frame.
  const read = async (expected) => {
    const result = await page.evaluate(
      async ({ row, expected }) => {
        const frame = () => new Promise(requestAnimationFrame);
        while (
          !document.querySelector(row) &&
          performance.now() - window.started < 10000
        )
          await frame();
        await frame();
        await frame();
        const elapsed = performance.now() - window.started;
        const rows = document.querySelectorAll(row);
        if (rows.length !== expected)
          throw Error("row count " + rows.length + " expected " + expected);
        return { elapsed, dom: document.getElementsByTagName("*").length };
      },
      { row, expected },
    );
    return result;
  };
  await page.evaluate(
    ({ mode, count }) => {
      window.started = performance.now();
      window.show(mode, count);
    },
    { mode, count },
  );
  if (!list) {
    await page.waitForSelector("#root > button");
    await page.evaluate(() => {
      window.started = performance.now();
      document.querySelector("#root > button").click();
    });
  }
  const { elapsed: openMs, dom } = await read(count);
  const search = [],
    restore = [];
  const query = async (value, expected) => {
    await page.evaluate(
      ({ input, value }) => {
        const field = document.querySelector(input);
        field.focus();
        window.started = performance.now();
        Object.getOwnPropertyDescriptor(
          HTMLInputElement.prototype,
          "value",
        ).set.call(field, value);
        field.dispatchEvent(new Event("input", { bubbles: true }));
      },
      { input, value },
    );
    return (await read(expected)).elapsed;
  };
  for (let i = 0; i <= repeats; i++) {
    const t = await query(last, 1);
    assert.ok((await page.locator(row).first().textContent()).includes(last));
    const r = await query("", count);
    if (i) {
      search.push(t);
      restore.push(r);
    }
  }
  // Focus the first item in the next chunk via ordinary keyboard traversal.
  if (count > 50) {
    await page.locator(row).nth(49).focus();
    await page.keyboard.press("Tab");
    assert.ok(
      await page
        .locator(row)
        .nth(50)
        .evaluate((n) => n === document.activeElement),
    );
  }
  const beforeLast = page.locator(row).nth(count - 2);
  await beforeLast.focus();
  await page.keyboard.press("Tab");
  const tail = page.locator(row).last();
  assert.ok(await tail.evaluate((n) => n === document.activeElement));
  const geometry = await tail.evaluate((n) => {
    const item = n.getBoundingClientRect();
    const ico = n.querySelector(".resource-symbol");
    const size = ico.getBoundingClientRect();
    const parent = n
      .closest(".resource-table,.connection-items")
      .getBoundingClientRect();
    return {
      visible: item.top >= parent.top - 1 && item.bottom <= parent.bottom + 1,
      icon:
        size.width > 0 &&
        size.height > 0 &&
        (ico.tagName === "IMG"
          ? ico.naturalWidth > 0
          : getComputedStyle(ico).content.startsWith("url(")),
    };
  });
  assert.ok(
    geometry.visible,
    "keyboard focus should scroll the last row into view",
  );
  assert.ok(geometry.icon, "the resource icon should be rendered");
  await page.keyboard.press("Enter");
  const attr = list ? "aria-current" : "aria-pressed";
  await page.waitForSelector(row + "[" + attr + '="true"]');
  assert.equal(await tail.getAttribute(attr), "true");
  if (list) {
    const sort = page.locator("button.resource-sort").first();
    await sort.click();
    await sort.click();
    assert.ok((await page.locator(row).first().textContent()).includes(last));
  }
  assert.deepEqual(errors, []);
  function stats(values) {
    values.sort((a, b) => a - b);
    return {
      medianMs:
        (values[Math.floor((repeats - 1) / 2)] +
          values[Math.floor(repeats / 2)]) /
        2,
      p95Ms: values[Math.ceil(repeats * 0.95) - 1],
    };
  }
  console.log({
    mode,
    count,
    dom,
    openMs,
    repeats,
    search: stats(search),
    restore: stats(restore),
  });
  await page.close();
}

async function main() {
  const dir = resolve(process.argv[2] || resolve(__dirname, ".."));
  const count = Number(process.argv[3] || 10000),
    repeats = Number(process.argv[4] || 20);
  const outputs = buildSync({
    stdin: { contents: entry, loader: "tsx", resolveDir: dir },
    write: false,
    bundle: true,
    minify: true,
    outdir: "benchmark",
    jsx: "automatic",
    platform: "browser",
    tsconfig: resolve(dir, "tsconfig.json"),
  }).outputFiles;
  const browser = await chromium.launch({
    channel: process.env.UI_BROWSER || "msedge",
    headless: true,
  });
  try {
    console.log({ browser: browser.version() });
    for (const mode of ["resources", "connections"])
      await run(browser, outputs, mode, count, repeats);
  } finally {
    await browser.close();
  }
}
main().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
