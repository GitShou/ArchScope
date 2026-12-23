// Read the current local demo histories only. No analysis or provider calls.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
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
        const metrics = await page
          .locator(".canvas svg")
          .evaluate(async (svg) => {
            await document.fonts.ready;
            const rect = (el) => el.getBoundingClientRect();
            const boxes = [
              ...svg.querySelectorAll("g[data-index] rect:first-of-type"),
            ].map(rect);
            const labels = [...svg.querySelectorAll("g[data-edge] text")].map(
              rect,
            );
            const overlap = (a, b) =>
              a.left < b.right &&
              b.left < a.right &&
              a.top < b.bottom &&
              b.top < a.bottom;
            const pairs = (entries) =>
              entries.reduce(
                (n, r, i) =>
                  n + entries.slice(i + 1).filter((b) => overlap(r, b)).length,
                0,
              );
            const segments = [];
            for (const [id, line] of [
              ...svg.querySelectorAll("g[data-edge] polyline"),
            ].entries()) {
              const pts = Array.from(line.points);
              for (let i = 1; i < pts.length; i++) {
                const a = pts[i - 1],
                  b = pts[i];
                if (a.x === b.x && a.y === b.y) continue;
                segments.push({
                  id,
                  x: Math.min(a.x, b.x),
                  y: Math.min(a.y, b.y),
                  u: Math.max(a.x, b.x),
                  v: Math.max(a.y, b.y),
                });
              }
            }
            let crosses = 0;
            for (const a of segments.filter((s) => s.x === s.u)) {
              for (const b of segments)
                if (
                  a.id !== b.id &&
                  b.y === b.v &&
                  a.x > b.x &&
                  a.x < b.u &&
                  b.y > a.y &&
                  b.y < a.v
                )
                  crosses++;
            }
            return {
              nodes: boxes.length,
              edges: labels.length,
              crosses,
              cardPairs: pairs(boxes),
              labelPairs: pairs(labels),
              onCard: labels.filter((a) => boxes.some((b) => overlap(a, b)))
                .length,
            };
          });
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
