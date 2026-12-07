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

const configTypeWithMinimap = `const config = JSON.parse(document.getElementById("viewer-config")!.textContent!) as {
    locale: "zh-CN" | "en";
    view: GaussianHtmlView;
    splatCount: number;
    assetFilename?: string;
    minimap?: {
        schemaVersion: number;
        source: string;
        label: string;
        width: number;
        height: number;
        bounds: { minX: number; maxX: number; minZ: number; maxZ: number };
        imageDataUrl: string;
        cameraPath?: [number, number][];
        clipTrajectories?: {
            clipIndex: number;
            label: string;
            color: string;
            cameraCount?: number;
            path: [number, number][];
        }[];
        pointCount?: number;
        cameraCount?: number;
    };
};`;

const fastChunkDecode = `    const fromBase64 = (Uint8Array as unknown as { fromBase64?: (input: string) => Uint8Array }).fromBase64;
    const decodeBase64Chunk = async (encoded: string): Promise<Uint8Array<ArrayBuffer>> => {
        if (typeof fromBase64 === "function") {
            return fromBase64(encoded) as Uint8Array<ArrayBuffer>;
        }
        try {
            const response = await fetch(\`data:application/octet-stream;base64,\${encoded}\`);
            if (response.ok) return new Uint8Array(await response.arrayBuffer());
        } catch {
            // Fall back to synchronous atob when data: fetch is restricted.
        }
        const binary = atob(encoded);
        const bytes = new Uint8Array(binary.length);
        for (let j = 0; j < binary.length; j++)
            bytes[j] = binary.charCodeAt(j);
        return bytes;
    };
    const chunks = Array.from(document.querySelectorAll<HTMLScriptElement>("[data-ply-chunk]"));
    const parts: BlobPart[] = [];
    for (let i = 0; i < chunks.length; i++) {
        if (disposed)
            return;
        parts.push(await decodeBase64Chunk(chunks[i].textContent!));
        chunks[i].textContent = "";
        chunks[i].remove();
        detail.textContent = \`\${Math.round((i + 1) / chunks.length * 50)}%\`;
        if ((i + 1) % 16 === 0) await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
    }`;

const translateMethod = `  orbitBy(degrees: number) {
    if (!Number.isFinite(degrees) || degrees === 0) return;
    this.cancelViewTransition();
    this.yaw += degrees;
    this.updateCamera();
  }

  translateBy(dx: number, dy: number, dz: number) {
    if (this.destroyed || !this.enabled) return;
    if (!Number.isFinite(dx) || !Number.isFinite(dy) || !Number.isFinite(dz)) return;
    this.cancelViewTransition(true);
    this.target.x += dx;
    this.target.y += dy;
    this.target.z += dz;
    this.updateCamera();
  }`;

const navigation = `
    const nav = document.querySelector("nav")!;
    nav.setAttribute("aria-label", "Viewer controls");
    const quality = document.createElement("button");
    quality.type = "button";
    quality.textContent = "Maximum quality";
    quality.setAttribute("aria-pressed", "false");
    quality.title = "Supersample the 3D preview where the GPU and viewport permit. Uses the same embedded scene.";
    const qualityStatus = document.createElement("span");
    qualityStatus.id = "preview-quality-status";
    qualityStatus.setAttribute("role", "status");
    qualityStatus.hidden = true;
    qualityStatus.style.cssText = "position:absolute;bottom:34px;left:16px;max-width:70vw;padding:4px 6px;background:#0e1117;color:#e8edf6;font-size:12px;pointer-events:none";
    document.body.appendChild(qualityStatus);
    quality.setAttribute("aria-describedby", qualityStatus.id);
    quality.onclick = () => {
        const enabled = quality.getAttribute("aria-pressed") !== "true";
        quality.setAttribute("aria-pressed", String(enabled));
        qualityStatus.hidden = !enabled;
        refreshResolution(enabled, (width, height, limit) => {
            qualityStatus.textContent = \`\${width} × \${height} render pixels\${limit ? " (" + limit + ")" : ""} · \${config.assetFilename ?? "model.ply"}\`;
        });
    };
    nav.insertBefore(quality, reset);
    const isEditableTarget = (target: EventTarget | null) =>
        target instanceof HTMLElement &&
        (target.isContentEditable || target.matches("input, select, textarea"));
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

    const moveKeys = new Set<string>();
    let moveFrame = 0;
    let moveLastAt = 0;
    let shiftBoost = false;
    const stopMove = () => {
        moveKeys.clear();
        shiftBoost = false;
        if (moveFrame) {
            cancelAnimationFrame(moveFrame);
            moveFrame = 0;
        }
    };
    const applyMoveStep = (dt: number) => {
        if (disposed || !controls || !controls.enabled || !moveKeys.size) return false;
        const fwd = (moveKeys.has("w") ? 1 : 0) - (moveKeys.has("s") ? 1 : 0);
        const strafe = (moveKeys.has("d") ? 1 : 0) - (moveKeys.has("a") ? 1 : 0);
        const up = (moveKeys.has("q") ? 1 : 0) - (moveKeys.has("e") ? 1 : 0);
        if (!fwd && !strafe && !up) return false;
        pause();
        const view = controls.snapshot();
        const yawRad = (view.yaw * Math.PI) / 180;
        const dx = -Math.sin(yawRad) * fwd + Math.cos(yawRad) * strafe;
        const dy = up;
        const dz = -Math.cos(yawRad) * fwd - Math.sin(yawRad) * strafe;
        const len = Math.hypot(dx, dy, dz);
        if (len <= 0) return false;
        const sceneSpan = worldBounds.halfExtents.length();
        const baseScale = Math.max(view.distance, sceneSpan * 0.25, 0.2);
        const speed = baseScale * 0.65 * (shiftBoost ? 2.5 : 1);
        const step = (speed * dt) / len;
        controls.translateBy(dx * step, dy * step, dz * step);
        app!.renderNextFrame = true;
        return true;
    };
    const tickMove = (now: number) => {
        moveFrame = 0;
        if (disposed || !controls || !controls.enabled || !moveKeys.size) {
            stopMove();
            return;
        }
        if (isEditableTarget(document.activeElement)) {
            stopMove();
            return;
        }
        const sampleAt = Math.max(moveLastAt, now);
        const dt = Math.min(0.05, Math.max(0.001, (sampleAt - moveLastAt) / 1000));
        moveLastAt = sampleAt;
        applyMoveStep(dt);
        moveFrame = requestAnimationFrame(tickMove);
    };
    window.addEventListener("keydown", event => {
        if (event.altKey || event.ctrlKey || event.metaKey) return;
        if (isEditableTarget(event.target) || isEditableTarget(document.activeElement)) return;
        const lower = event.key.toLowerCase();
        if (lower === "escape" && moveKeys.size) {
            stopMove();
            return;
        }
        if (lower === "w" || lower === "a" || lower === "s" || lower === "d" || lower === "q" || lower === "e") {
            event.preventDefault();
            shiftBoost = event.shiftKey;
            const added = !moveKeys.has(lower);
            moveKeys.add(lower);
            if (added && !event.repeat) {
                applyMoveStep(1 / 30);
                moveLastAt = performance.now();
            }
            if (!moveFrame) {
                moveLastAt = performance.now();
                moveFrame = requestAnimationFrame(tickMove);
            }
            return;
        }
        if (event.key === "+" || event.key === "=") zoom(-1);
        else if (event.key === "-") zoom(1);
        else if (lower === "r") reset.click();
        else return;
        event.preventDefault();
    });
    window.addEventListener("keyup", event => {
        shiftBoost = event.shiftKey;
        const lower = event.key.toLowerCase();
        if (moveKeys.delete(lower) && !moveKeys.size) stopMove();
    });
    window.addEventListener("blur", stopMove);
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) stopMove();
    });

    if (config.minimap) {
        const minimapConfig = config.minimap;
        const minimapStyle = document.createElement("style");
        minimapStyle.textContent =
            "#minimap{position:absolute;top:60px;left:16px;z-index:10;pointer-events:none;" +
            "background:rgba(14,17,23,0.84);border:1px solid #3d4657;border-radius:6px;" +
            "padding:6px;box-shadow:0 4px 16px rgba(0,0,0,0.45);backdrop-filter:blur(6px);" +
            "display:flex;flex-direction:column;gap:4px;user-select:none}" +
            "#minimap-canvas{display:block;width:168px;height:168px;border-radius:4px;" +
            "background:#0b0e14;border:1px solid rgba(170,182,202,0.18)}" +
            "#minimap-meta{display:flex;align-items:center;justify-content:space-between;" +
            "gap:8px;font-size:11px;line-height:1.2;color:#cbd5e4;letter-spacing:0.01em}" +
            "#minimap-meta .mm-source{font-weight:600;color:#e8edf6}" +
            "#minimap-meta .mm-state{color:#aab6ca;font-variant-numeric:tabular-nums}" +
            "#minimap-legend{display:flex;flex-wrap:wrap;gap:4px 8px;max-width:168px;" +
            "font-size:10px;line-height:1.2;color:#cbd5e4;padding-top:2px;" +
            "border-top:1px solid rgba(170,182,202,0.16)}" +
            "#minimap-legend .mm-item{display:inline-flex;align-items:center;gap:4px;max-width:78px}" +
            "#minimap-legend .mm-swatch{width:7px;height:7px;border-radius:50%;flex:none}" +
            "#minimap-legend .mm-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}" +
            "@media(max-width:600px){#minimap{top:56px;left:12px;padding:4px}" +
            "#minimap-canvas{width:128px;height:128px}#minimap-legend{max-width:128px}}";
        document.head.appendChild(minimapStyle);

        const minimapEl = document.createElement("div");
        minimapEl.id = "minimap";
        minimapEl.setAttribute("role", "region");
        minimapEl.setAttribute("aria-label", \`\${minimapConfig.label} minimap\`);
        minimapEl.dataset.source = minimapConfig.source;
        const clipTracks = Array.isArray(minimapConfig.clipTrajectories) && minimapConfig.clipTrajectories.length > 1
            ? minimapConfig.clipTrajectories
            : null;
        minimapEl.dataset.clipCount = String(clipTracks ? clipTracks.length : 1);

        const mapCanvas = document.createElement("canvas");
        mapCanvas.id = "minimap-canvas";
        const displaySize = 168;
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        mapCanvas.width = Math.round(displaySize * dpr);
        mapCanvas.height = Math.round(displaySize * dpr);

        const meta = document.createElement("div");
        meta.id = "minimap-meta";
        const sourceTag = document.createElement("span");
        sourceTag.className = "mm-source";
        sourceTag.textContent = clipTracks
            ? \`\${minimapConfig.label} · \${clipTracks.length} clips\`
            : minimapConfig.label;
        const stateTag = document.createElement("span");
        stateTag.className = "mm-state";
        stateTag.textContent = "Live";
        meta.append(sourceTag, stateTag);
        minimapEl.append(mapCanvas, meta);
        if (clipTracks) {
            const legend = document.createElement("div");
            legend.id = "minimap-legend";
            const maxVisible = 6;
            for (const track of clipTracks.slice(0, maxVisible)) {
                const item = document.createElement("span");
                item.className = "mm-item";
                const swatch = document.createElement("span");
                swatch.className = "mm-swatch";
                swatch.style.background = track.color;
                const name = document.createElement("span");
                name.className = "mm-name";
                name.textContent = track.label;
                item.append(swatch, name);
                legend.append(item);
            }
            if (clipTracks.length > maxVisible) {
                const extra = document.createElement("span");
                extra.className = "mm-item";
                extra.textContent = \`+\${clipTracks.length - maxVisible} more\`;
                legend.append(extra);
            }
            minimapEl.append(legend);
        }
        document.body.appendChild(minimapEl);

        const ctx = mapCanvas.getContext("2d");
        let mapImgLoaded = false;
        let minimapDirty = true;
        const mapImg = new Image();
        mapImg.onload = () => {
            mapImgLoaded = true;
            minimapDirty = true;
            drawMinimap();
        };
        mapImg.src = minimapConfig.imageDataUrl;

        const { minX, maxX, minZ, maxZ } = minimapConfig.bounds;
        const spanX = Math.max(maxX - minX, 1e-4);
        const spanZ = Math.max(maxZ - minZ, 1e-4);
        const toPixel = (wx: number, wz: number): [number, number] => [
            ((wx - minX) / spanX) * displaySize,
            ((wz - minZ) / spanZ) * displaySize,
        ];

        let lastKey = "";
        const drawMinimap = () => {
            if (!ctx || disposed) return;
            const pos = camera.getPosition();
            const fwd = camera.forward;
            let dirX = fwd.x;
            let dirZ = fwd.z;
            if (Math.hypot(dirX, dirZ) < 1e-4) {
                const yawRad = (controls!.snapshot().yaw * Math.PI) / 180;
                dirX = -Math.sin(yawRad);
                dirZ = -Math.cos(yawRad);
            }
            const angle = Math.atan2(dirZ, dirX);
            const stateKey = \`\${pos.x.toFixed(4)},\${pos.y.toFixed(4)},\${pos.z.toFixed(4)},\${angle.toFixed(3)}\`;
            if (!minimapDirty && stateKey === lastKey) return;
            minimapDirty = false;
            lastKey = stateKey;

            ctx.save();
            ctx.scale(dpr, dpr);
            ctx.fillStyle = "#0b0e14";
            ctx.fillRect(0, 0, displaySize, displaySize);

            ctx.strokeStyle = "rgba(170, 182, 202, 0.12)";
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(displaySize / 2, 0);
            ctx.lineTo(displaySize / 2, displaySize);
            ctx.moveTo(0, displaySize / 2);
            ctx.lineTo(displaySize, displaySize / 2);
            ctx.stroke();

            if (mapImgLoaded) {
                ctx.drawImage(mapImg, 0, 0, displaySize, displaySize);
            }

            if (clipTracks) {
                ctx.lineWidth = 1.75;
                ctx.lineJoin = "round";
                ctx.lineCap = "round";
                for (const track of clipTracks) {
                    if (!track.path || track.path.length === 0) continue;
                    ctx.strokeStyle = track.color;
                    ctx.fillStyle = track.color;
                    if (track.path.length >= 2) {
                        ctx.beginPath();
                        track.path.forEach(([cx, cz], idx) => {
                            const [pu, pv] = toPixel(cx, cz);
                            if (idx === 0) ctx.moveTo(pu, pv);
                            else ctx.lineTo(pu, pv);
                        });
                        ctx.stroke();
                    } else {
                        const [pu, pv] = toPixel(track.path[0][0], track.path[0][1]);
                        ctx.beginPath();
                        ctx.arc(pu, pv, 2.2, 0, Math.PI * 2);
                        ctx.fill();
                    }
                }
            } else if (minimapConfig.cameraPath && minimapConfig.cameraPath.length >= 2) {
                ctx.strokeStyle = "rgba(104, 150, 255, 0.55)";
                ctx.lineWidth = 1.5;
                ctx.lineJoin = "round";
                ctx.lineCap = "round";
                ctx.beginPath();
                minimapConfig.cameraPath.forEach(([cx, cz], idx) => {
                    const [pu, pv] = toPixel(cx, cz);
                    if (idx === 0) ctx.moveTo(pu, pv);
                    else ctx.lineTo(pu, pv);
                });
                ctx.stroke();
            }

            const [rawU, rawV] = toPixel(pos.x, pos.z);
            const pad = 7;
            const clamped = rawU < pad || rawU > displaySize - pad || rawV < pad || rawV > displaySize - pad;
            const u = Math.max(pad, Math.min(displaySize - pad, rawU));
            const v = Math.max(pad, Math.min(displaySize - pad, rawV));

            ctx.fillStyle = "rgba(255, 45, 59, 0.28)";
            ctx.beginPath();
            ctx.moveTo(u, v);
            ctx.arc(u, v, 18, angle - 0.45, angle + 0.45);
            ctx.closePath();
            ctx.fill();

            ctx.fillStyle = "rgba(255, 45, 59, 0.35)";
            ctx.beginPath();
            ctx.arc(u, v, 7.5, 0, Math.PI * 2);
            ctx.fill();

            ctx.fillStyle = "#ff2d3b";
            ctx.strokeStyle = "#ffffff";
            ctx.lineWidth = 1.5;
            ctx.beginPath();
            ctx.arc(u, v, 4.2, 0, Math.PI * 2);
            ctx.fill();
            ctx.stroke();

            ctx.restore();

            minimapEl.dataset.userX = pos.x.toFixed(4);
            minimapEl.dataset.userY = pos.y.toFixed(4);
            minimapEl.dataset.userZ = pos.z.toFixed(4);
            minimapEl.dataset.dotU = u.toFixed(2);
            minimapEl.dataset.dotV = v.toFixed(2);
            minimapEl.dataset.clamped = clamped ? "1" : "0";
            stateTag.textContent = clamped ? "Edge" : "Live";
        };

        drawMinimap();
        app!.on("update", drawMinimap);
    }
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
        let result = replaceOnce(
          source.replaceAll("\r\n", "\n"),
          `const config = JSON.parse(document.getElementById("viewer-config")!.textContent!) as {\n    locale: "zh-CN" | "en";\n    view: GaussianHtmlView;\n    splatCount: number;\n};`,
          configTypeWithMinimap,
        );
        result = replaceOnce(result, "releaseResolution = configureViewerResolution(app);",
          `const resolution = configureViewerResolution(app);
    releaseResolution = resolution.dispose;
    const refreshResolution = resolution.setMaximumQuality;`);
        result = replaceOnce(result, "controls.enabled = true;", "controls.enabled = true;\n" + navigation);
        result = replaceOnce(result, "Left: rotate · Right: pan · Wheel: zoom",
          "Drag: orbit · Shift+drag or right drag: pan · WASD: move · Q/E: up/down · Scroll or +/−: zoom · R: reset");
        result = replaceOnce(
          result,
          `    const chunks = Array.from(document.querySelectorAll<HTMLScriptElement>("[data-ply-chunk]"));\n` +
          `    const parts: BlobPart[] = [];\n` +
          `    for (let i = 0; i < chunks.length; i++) {\n` +
          `        if (disposed)\n` +
          `            return;\n` +
          `        const binary = atob(chunks[i].textContent!);\n` +
          `        const bytes = new Uint8Array(binary.length);\n` +
          `        for (let j = 0; j < binary.length; j++)\n` +
          `            bytes[j] = binary.charCodeAt(j);\n` +
          `        parts.push(bytes);\n` +
          `        chunks[i].textContent = "";\n` +
          `        chunks[i].remove();\n` +
          `        detail.textContent = \`\${Math.round((i + 1) / chunks.length * 50)}%\`;\n` +
          `        await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));\n` +
          `    }`,
          fastChunkDecode,
        );
        result = replaceOnce(
          result,
          'asset = new Asset("Gaussian model", "gsplat", { url: objectUrl, filename: "model.ply" }, { reorder: false });',
          'asset = new Asset("Gaussian model", "gsplat", { url: objectUrl, filename: config.assetFilename ?? "model.ply" }, { reorder: false });',
        );
        return result;
      }
      if (file.endsWith("/html-viewer/resolution.ts")) {
        let result = replaceOnce(source.replaceAll("\r\n", "\n"),
          "configureViewerResolution(app: Application): () => void {",
          "configureViewerResolution(app: Application) {\n  let maximumQuality = false;\n  let reportQuality: ((width: number, height: number, limit: string) => void) | undefined;");
        result = replaceOnce(result,
          "device.maxPixelRatio = viewerPixelRatio(width, height, window.devicePixelRatio, device.maxTextureSize, bufferLimit);",
          `const nativeRatio = viewerPixelRatio(width, height, window.devicePixelRatio, device.maxTextureSize, bufferLimit);
    // 4K's pixel budget bounds the optional overdraw and color/depth targets.
    // Never lower the existing native resolution, even above this budget.
    const cappedRatio = Math.sqrt((3840 * 2160) / (width * height));
    const requested = maximumQuality ? Math.max(nativeRatio, Math.min(2 * nativeRatio, cappedRatio)) : nativeRatio;
    device.maxPixelRatio = viewerPixelRatio(width, height, requested, device.maxTextureSize, bufferLimit);`);
        result = replaceOnce(result, "FILLMODE_FILL_WINDOW, RESOLUTION_AUTO,",
          "FILLMODE_FILL_WINDOW, RESOLUTION_AUTO, RESOLUTION_FIXED,");
        result = replaceOnce(result,
          "  let maximumQuality = false;",
          "  let maximumQuality = false;\n  let fixedResolution = false;");
        result = replaceOnce(result,
          "    app.setCanvasResolution(RESOLUTION_AUTO, width, height);\n    app.resizeCanvas(width, height);",
          `    if (maximumQuality) {
      // PlayCanvas AUTO always clamps to the browser's DPR. FIXED keeps
      // physical sampling independent of the canvas's CSS dimensions.
      if (!fixedResolution) {
        app.setCanvasResolution(RESOLUTION_FIXED, width, height);
        fixedResolution = true;
      }
      app.resizeCanvas(width, height);
      const pixelWidth = Math.max(1, Math.floor(width * device.maxPixelRatio));
      const pixelHeight = Math.max(1, Math.floor(height * device.maxPixelRatio));
      if (device.width !== pixelWidth || device.height !== pixelHeight) {
        device.setResolution(pixelWidth, pixelHeight);
      }
      const limit = device.maxPixelRatio <= nativeRatio
        ? "native only: render limit"
        : device.maxPixelRatio < 2 * nativeRatio ? "supersampling capped" : "";
      reportQuality?.(device.width, device.height, limit);
    } else {
      app.setCanvasResolution(RESOLUTION_AUTO, width, height);
      fixedResolution = false;
      app.resizeCanvas(width, height);
    }`);
        return replaceOnce(result,
          '  return () => {\n    window.removeEventListener("resize", resize);\n    pixelRatioQuery?.removeEventListener("change", onPixelRatioChange);\n    pixelRatioQuery = undefined;\n  };',
          `  return {
    setMaximumQuality(value: boolean, report: (width: number, height: number, limit: string) => void) {
      maximumQuality = value;
      reportQuality = value ? report : undefined;
      resize();
    },
    dispose() {
      window.removeEventListener("resize", resize);
      pixelRatioQuery?.removeEventListener("change", onPixelRatioChange);
      pixelRatioQuery = undefined;
    }
  };`);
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
        result = replaceOnce(result,
          `  orbitBy(degrees: number) {\n    if (!Number.isFinite(degrees) || degrees === 0) return;\n    this.cancelViewTransition();\n    this.yaw += degrees;\n    this.updateCamera();\n  }`,
          translateMethod);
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
