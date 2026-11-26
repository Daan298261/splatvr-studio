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
  const canvas = page.locator("#scene");
  async function frame() {
    await page.evaluate(async () => {
      for (let i = 0; i < 12; i++) await new Promise(requestAnimationFrame);
    });
    return canvas.screenshot();
  }
  const opening = await frame();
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
  await page.keyboard.press("r");
  assert(!panned.equals(await frame()), "R must reset the view");
  assert.deepEqual(requests, []);
  assert.deepEqual(errors, []);
  console.log(renderer + " | zoom, orbit, pan and reset passed; no external requests or page errors");
} finally {
  await browser.close();
}
