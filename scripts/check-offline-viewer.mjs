// Exercise the single-file renderer in a fresh offline browser profile.
import { strict as assert } from "node:assert";
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [, , checkout, preview, browserPath] = process.argv;
if (!checkout || !preview || !browserPath) {
  throw new Error("Usage: check-offline-viewer.mjs <checkout> <preview.html> <chrome.exe>");
}
const require = createRequire(path.join(path.resolve(checkout), "package.json"));
const { chromium } = require("@playwright/test");
const browser = await chromium.launch({
  executablePath: browserPath,
  args: ["--disable-background-networking"],
});
try {
  const context = await browser.newContext({ offline: true, viewport: { width: 1100, height: 780 } });
  const page = await context.newPage();
  const entryUrl = pathToFileURL(path.resolve(preview)).href;
  const requests = [];
  const errors = [];
  page.on("request", request => {
    if (request.url() !== entryUrl && !/^(blob:|data:)/.test(request.url())) {
      requests.push(request.url());
    }
  });
  page.on("pageerror", error => errors.push(error.message));
  await page.goto(entryUrl, { timeout: 120_000 });
  await page.getByRole("button", { name: "Zoom in", exact: true }).waitFor({ timeout: 120_000 });
  const renderer = await page.locator("#status").innerText();
  assert.match(renderer, /^(WEBGPU|WEBGL2).*Shift\+drag/);
  assert.match(renderer, /WASD: move.*Q\/E: up\/down/);
  const canvas = page.locator("#scene");
  async function frame() {
    await page.evaluate(async () => {
      for (let i = 0; i < 12; i++) await new Promise(requestAnimationFrame);
    });
    return canvas.screenshot();
  }
  async function holdKey(key, durationMs = 220) {
    await page.keyboard.down(key);
    await page.waitForTimeout(durationMs);
    await page.keyboard.up(key);
    return frame();
  }
  async function minimapState() {
    return page.evaluate(() => {
      const el = document.getElementById("minimap");
      if (!el) return null;
      const rect = el.getBoundingClientRect();
      return {
        source: el.dataset.source ?? "",
        clipCount: Number(el.dataset.clipCount ?? "1"),
        hasLegend: document.getElementById("minimap-legend") !== null,
        x: Number(el.dataset.userX),
        y: Number(el.dataset.userY),
        z: Number(el.dataset.userZ),
        dotU: Number(el.dataset.dotU),
        dotV: Number(el.dataset.dotV),
        left: rect.left,
        top: rect.top,
        width: rect.width,
        height: rect.height,
      };
    });
  }

  const opening = await frame();
  const startMap = await minimapState();
  if (startMap !== null) {
    assert(startMap.left >= 0 && startMap.left < 40, `Minimap must be top-left (left=${startMap.left})`);
    assert(startMap.top >= 40 && startMap.top < 120, `Minimap must be top-left (top=${startMap.top})`);
    assert(startMap.width >= 120 && startMap.height >= 120, "Minimap must have visible dimensions");
    // Verify red user-position dot pixels are rendered around (dotU, dotV) on the minimap canvas.
    const hasRedDot = await page.evaluate(() => {
      const mapEl = document.getElementById("minimap");
      const mapCanvas = document.getElementById("minimap-canvas");
      if (!mapEl || !(mapCanvas instanceof HTMLCanvasElement)) return false;
      const ctx = mapCanvas.getContext("2d");
      if (!ctx) return false;
      const dpr = mapCanvas.width / mapCanvas.getBoundingClientRect().width;
      const cx = Math.round(Number(mapEl.dataset.dotU) * dpr);
      const cy = Math.round(Number(mapEl.dataset.dotV) * dpr);
      const data = ctx.getImageData(Math.max(0, cx - 6), Math.max(0, cy - 6), 13, 13).data;
      for (let i = 0; i < data.length; i += 4) {
        if (data[i] > 210 && data[i + 1] < 80 && data[i + 2] < 90 && data[i + 3] > 200) {
          return true;
        }
      }
      return false;
    });
    assert(hasRedDot, "Minimap canvas must render a red user position dot");
    if (startMap.clipCount > 1) {
      assert(startMap.hasLegend, "Multi-clip minimap must render color-coded clip legend");
    }
  }

  await page.getByRole("button", { name: "Zoom in", exact: true }).click();
  const zoomed = await frame();
  assert(!opening.equals(zoomed), "Zoom in must change the view");
  await page.getByRole("button", { name: "Zoom out", exact: true }).click();
  const zoomedOut = await frame();
  assert(!zoomed.equals(zoomedOut), "Zoom out must change the view");
  await page.keyboard.press("Equal");
  const keyboardZoom = await frame();
  assert(!zoomedOut.equals(keyboardZoom), "Keyboard zoom must work with toolbar focus");

  await page.mouse.move(520, 380);
  await page.mouse.down();
  await page.mouse.move(570, 395, { steps: 6 });
  await page.mouse.up();
  const orbited = await frame();
  assert(!keyboardZoom.equals(orbited), "Drag must orbit");

  await page.keyboard.down("Shift");
  await page.mouse.down();
  await page.mouse.move(620, 420, { steps: 6 });
  await page.mouse.up();
  await page.keyboard.up("Shift");
  const panned = await frame();
  assert(!orbited.equals(panned), "Shift-drag must pan");

  // Reset to a known starting pose before exercising WASD + Q/E.
  await page.keyboard.press("r");
  const resetFrame = await frame();
  assert(!panned.equals(resetFrame), "R must reset the view");

  const beforeMove = await minimapState();
  const afterW = await holdKey("w");
  assert(!resetFrame.equals(afterW), "W must move the camera forward");
  const afterWMap = await minimapState();
  if (beforeMove && afterWMap) {
    const movedHoriz = Math.hypot(afterWMap.x - beforeMove.x, afterWMap.z - beforeMove.z);
    assert(movedHoriz > 1e-3, "W must move horizontal camera position on minimap");
    assert(Math.abs(afterWMap.y - beforeMove.y) < 1e-3, "W must stay horizontal");
    const movedDot = Math.hypot(afterWMap.dotU - beforeMove.dotU, afterWMap.dotV - beforeMove.dotV);
    assert(movedDot > 0.1, "W must visibly update the minimap red dot");
  }

  const afterD = await holdKey("d");
  assert(!afterW.equals(afterD), "D must strafe the camera right");
  const afterDMap = await minimapState();
  if (afterWMap && afterDMap) {
    const strafedHoriz = Math.hypot(afterDMap.x - afterWMap.x, afterDMap.z - afterWMap.z);
    assert(strafedHoriz > 1e-3, "D must move horizontal camera position on minimap");
  }

  const afterQ = await holdKey("q");
  assert(!afterD.equals(afterQ), "Q must move the camera up");
  const afterQMap = await minimapState();
  if (afterDMap && afterQMap) {
    assert(afterQMap.y > afterDMap.y + 1e-3, `Q must increase world Y (${afterDMap.y} -> ${afterQMap.y})`);
  }

  const afterE = await holdKey("e");
  assert(!afterQ.equals(afterE), "E must move the camera down");
  const afterEMap = await minimapState();
  if (afterQMap && afterEMap) {
    assert(afterEMap.y < afterQMap.y - 1e-3, `E must decrease world Y (${afterQMap.y} -> ${afterEMap.y})`);
  }

  // Keystrokes inside input / textarea / select must be ignored by camera navigation.
  await page.evaluate(() => {
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
  });
  await page.waitForTimeout(350);
  const beforeInputFrame = await frame();
  const beforeInputState = await minimapState();
  for (const tag of ["input", "textarea", "select"]) {
    await page.evaluate(tagName => {
      const existing = document.getElementById("test-focus-field");
      if (existing) existing.remove();
      const field = document.createElement(tagName);
      field.id = "test-focus-field";
      if (tagName === "select") {
        const opt = document.createElement("option");
        opt.textContent = "A";
        field.appendChild(opt);
      }
      field.style.position = "fixed";
      field.style.left = "20px";
      field.style.bottom = "40px";
      document.body.appendChild(field);
      field.focus();
    }, tag);
    await page.keyboard.down("w");
    await page.waitForTimeout(160);
    await page.keyboard.up("w");
    await page.keyboard.press("q");
    await page.keyboard.press("r");
  }
  await page.evaluate(() => document.getElementById("test-focus-field")?.remove());
  const afterInputFrame = await frame();
  const afterInputState = await minimapState();
  assert(beforeInputFrame.equals(afterInputFrame), "Keys while input/textarea/select focused must not move camera");
  if (beforeInputState && afterInputState) {
    assert.equal(afterInputState.x, beforeInputState.x);
    assert.equal(afterInputState.y, beforeInputState.y);
    assert.equal(afterInputState.z, beforeInputState.z);
  }

  // Final reset returns the minimap dot to its starting position.
  await page.keyboard.press("r");
  await frame();
  const finalMap = await minimapState();
  if (startMap && finalMap) {
    assert(Math.hypot(finalMap.x - startMap.x, finalMap.z - startMap.z) < 1e-3, "R must reset minimap dot");
  }

  assert.deepEqual(requests, []);
  assert.deepEqual(errors, []);
  const mapSummary = startMap
    ? ` | minimap=${startMap.source}${startMap.clipCount > 1 ? `(${startMap.clipCount} clips)` : ""}`
    : "";
  console.log(renderer + mapSummary + " | zoom, orbit, pan, WASD/QE, input-guard, minimap and reset passed; no external requests or page errors");
} finally {
  await browser.close();
}
