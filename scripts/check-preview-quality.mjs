import { strict as assert } from "node:assert";
import { createRequire } from "node:module";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [, , checkout, baseline, candidate, browserPath, output] = process.argv;
if (!output) throw new Error("Usage: check-preview-quality.mjs <checkout> <baseline.html> <candidate.html> <chrome> <output-dir>");
const { chromium } = createRequire(path.join(path.resolve(checkout), "package.json"))("@playwright/test");
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ executablePath: browserPath, args: ["--disable-background-networking", "--enable-unsafe-webgpu"] });
const sites = [];
let baselineStill;
try {
  for (const [label, file, dpr, withToggle] of [
    ["baseline", baseline, 1, false],
    ["native-hidpi", baseline, 2, false],
    ["candidate", candidate, 1, true],
  ]) {
    const context = await browser.newContext({ offline: true, deviceScaleFactor: dpr, viewport: { width: 1100, height: 780 } });
    try {
      const page = await context.newPage();
      const entry = pathToFileURL(path.resolve(file)).href;
      const errors = [], external = [];
      page.on("pageerror", e => errors.push(e.message));
      page.on("request", r => { if (r.url() !== entry && !/^(data:|blob:)/.test(r.url())) external.push(r.url()); });
      const start = Date.now();
      await page.goto(entry, { timeout: 120_000 });
      await page.getByRole("button", { name: "Zoom in", exact: true }).waitFor({ timeout: 120_000 });
      const loadMs = Date.now() - start;
      const canvas = page.locator("#scene");
      const dims = () => canvas.evaluate(el => [el.width, el.height, el.clientWidth, el.clientHeight]);
      const still = async (name) => {
        await page.evaluate(async () => { for (let i=0; i<10; i++) await new Promise(requestAnimationFrame); });
        return await page.screenshot({ scale: "css", clip: { x: 8, y: 120, width: 1084, height: 590 }, path: path.join(output, name + ".png") });
      };
      const opening = await still(label);
      const native = await dims();
      if (label === "baseline") baselineStill = opening;
      assert.deepEqual(native, [1100*dpr, 780*dpr, 1100, 780]);
      let maximum = null;
      if (withToggle) {
        assert.deepEqual(opening, baselineStill, "Normal quality must preserve the baseline image");
        const button = page.getByRole("button", { name: "Maximum quality", exact: true });
        assert.equal(await button.getAttribute("aria-pressed"), "false");
        const toggleStart = Date.now();
        await button.click();
        const maximumStill = await still("candidate-maximum");
        maximum = { dims: await dims(), captureMs: Date.now() - toggleStart };
        assert.notDeepEqual(maximumStill, opening, "Supersampling must redraw the scene");
        assert.equal(await button.getAttribute("aria-pressed"), "true");
        const qualityStatus = page.locator("#preview-quality-status");
        await qualityStatus.waitFor({ state: "visible" });
        assert.match(await qualityStatus.innerText(), /2200 × 1560 render pixels/);
        await page.keyboard.press("r");
        assert.equal(await button.getAttribute("aria-pressed"), "true");
        assert.deepEqual(await still("candidate-maximum-reset"), maximumStill);
        assert.deepEqual(await dims(), [2200, 1560, 1100, 780]);
        // The size is recomputed (not frozen) when the browser viewport changes.
        await page.setViewportSize({ width: 1000, height: 740 });
        await page.waitForFunction(() => document.getElementById("scene").width === 2000);
        assert.match(await qualityStatus.innerText(), /2000 × 1480 render pixels/);
        await page.setViewportSize({ width: 1100, height: 780 });
        await page.waitForFunction(() => document.getElementById("scene").width === 2200);
        await button.click();
        assert.equal(await button.getAttribute("aria-pressed"), "false");
        assert.deepEqual(await dims(), native);
        await qualityStatus.waitFor({ state: "hidden" });
        const returned = await still("candidate-return");
        assert.deepEqual(returned, opening);
      }
      const renderer = await page.locator("#status").innerText();
      const adapter = await page.evaluate(async () => { const a=await navigator.gpu?.requestAdapter({ powerPreference:"high-performance" }); return a && { vendor:a.info.vendor, architecture:a.info.architecture, device:a.info.device, description:a.info.description, fallback:a.info.isFallbackAdapter }; });
      assert.match(renderer, /^(WEBGPU|WEBGL2) \/ UNIFIED GSPLAT/);
      assert.deepEqual(errors, []);
      assert.deepEqual(external, []);
      sites.push({ label, native, maximum, loadMs, renderer, adapter, pageErrors: errors.length, externalRequests: external.length });
    } finally { await context.close(); }
  }
  console.log(JSON.stringify(sites, null, 2));
} finally { await browser.close(); }

