// Read the current local demo histories only. No analysis or provider calls.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const { diagramMetrics } = require("./diagram-metrics.cjs");
async function run() {
  const browser = await chromium.launch({ channel: "chrome" });
  try {
    const ports = process.argv.slice(2);
    assert.ok(ports.length, "Supply local demo ports");
    for (const port of ports) {
      assert.match(port, /^\d{1,5}$/);
      const page = await browser.newPage({
        viewport: { width: 1440, height: 850 },
      });
      await page.route("**/*", (route) =>
        new URL(route.request().url()).origin === "http://127.0.0.1:" + port
          ? route.continue()
          : route.abort(),
      );
      await page.goto("http://127.0.0.1:" + port);
      const depth = page.getByLabel("構成図の詳細度");
      await page.waitForSelector(".canvas svg g[data-index]");
      for (const level of [1, 2, 3, 4]) {
        await depth.selectOption(String(level));
        await page.waitForSelector(".canvas svg g[data-index]");
        const metrics = await diagramMetrics(page);
        console.log(port, level, JSON.stringify(metrics));
        assert.equal(metrics.cardPairs, 0);
      }
      await page.close();
    }
  } finally {
    await browser.close();
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
