// Build a SplatVR-specific offline viewer from the pinned, unmodified OOOSplat checkout.
import path from "node:path";
import { pathToFileURL } from "node:url";

const [, , checkout, destination] = process.argv;
if (!checkout || !destination) throw new Error("Usage: build-offline-viewer.mjs <checkout> <output-dir>");
const root = path.resolve(checkout);
const { build } = await import(pathToFileURL(path.join(root, "node_modules/vite/dist/node/index.js")).href);

function replaceOnce(source, before, after) {
  const index = source.indexOf(before);
  if (index < 0 || source.indexOf(before, index + before.length) !== -1) {
    throw new Error(`Pinned viewer source changed: ${before}`);
  }
  return source.slice(0, index) + after + source.slice(index + before.length);
}

const navigation = `
    const nav = document.querySelector("nav")!;
    nav.setAttribute("aria-label", "Viewer controls");
    const zoom = (direction: number) => {
        pause();
        const view = controls!.snapshot();
        view.distance = Math.max(0.01, Math.min(1_000_000, view.distance * Math.exp(direction * 0.12)));
        controls!.restore(view);
        app!.renderNextFrame = true;
    };
    for (const [label, symbol, direction] of [["Zoom in", "+", -1], ["Zoom out", "−", 1]] as const) {
        const button = document.createElement("button");
        button.textContent = symbol;
        button.setAttribute("aria-label", label);
        button.title = label;
        button.onclick = () => zoom(direction);
        nav.insertBefore(button, reset);
    }
    window.addEventListener("keydown", event => {
        if (event.altKey || event.ctrlKey || event.metaKey) return;
        if (event.target instanceof HTMLElement &&
            (event.target.isContentEditable || event.target.matches("input, select, textarea"))) return;
        if (event.key === "+" || event.key === "=") zoom(-1);
        else if (event.key === "-") zoom(1);
        else if (event.key.toLowerCase() === "r") reset.click();
        else return;
        event.preventDefault();
    });
`;

await build({
  configFile: false,
  root,
  logLevel: "warn",
  define: { "import.meta.url": "location.href" },
  plugins: [{
    name: "splatvr-offline-navigation",
    enforce: "pre",
    transform(source, id) {
      const file = id.replaceAll("\\", "/");
      if (file.endsWith("/html-viewer/viewer.ts")) {
        let result = replaceOnce(source, "controls.enabled = true;", "controls.enabled = true;\n" + navigation);
        result = replaceOnce(result, "Left: rotate · Right: pan · Wheel: zoom",
          "Drag: orbit · Shift+drag or right drag: pan · Scroll or +/−: zoom · R: reset");
        return replaceOnce(result, "await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));",
          "if ((i + 1) % 16 === 0) await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));");
      }
      if (file.endsWith("/GaussianViewer/ViewerControls.ts")) {
        let result = replaceOnce(source.replaceAll("\r\n", "\n"),
          'event.button === this.orbitButton ? "orbit" : "pan"',
          'event.button === this.orbitButton && !event.shiftKey ? "orbit" : "pan"');
        result = replaceOnce(result,
          "this.beginRollLeveling();\n      this.yaw -= dx * 0.3;",
          "this.beginRollLeveling();\n      this.yaw -= dx * 0.18;");
        result = replaceOnce(result, "\n      this.pitch = Math.max(-MAX_ORBIT_PITCH, Math.min(MAX_ORBIT_PITCH, this.pitch + dy * 0.3));",
          "\n      this.pitch = Math.max(-MAX_ORBIT_PITCH, Math.min(MAX_ORBIT_PITCH, this.pitch + dy * 0.18));");
        return replaceOnce(result,
          "const delta = Math.max(-240, Math.min(240, event.deltaY * modeScale));",
          "const delta = Math.max(-160, Math.min(160, event.deltaY * modeScale * 0.7));");
      }
    },
  }],
  build: {
    target: "es2022",
    outDir: path.resolve(destination),
    emptyOutDir: false,
    minify: true,
    lib: {
      entry: path.join(root, "html-viewer/viewer.ts"),
      name: "OOOSplatOffline",
      formats: ["iife"],
      fileName: () => "runtime.js",
    },
  },
});
