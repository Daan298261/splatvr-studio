# Desktop case workspace

The Windows development UI uses the same local video importer, pinned OOOSplat engine chain and atomic export code as the command line. The navy header, blue actions and white panels are inspired by Forensic Collector. SplatVR groups controls by source, reconstruction settings, run activity and outputs.

1. Set up the local environment in [Windows setup](../README.md#windows-setup). Prepare the pinned OOOSplat checkout and build its offline viewer for HTML preview. [Engine and viewer setup](LOCAL-WORKFLOW.md)
2. Open the installed **SplatVR Studio** from Windows Start. The app loads its bundled engine automatically. For development from a checkout, set `SPLATVR_UPSTREAM` to the verified native checkout before running `Launch SplatVR Studio.cmd`.
3. Use **Browse** to select MP4/MOV videos and/or JPEG/PNG photos (hold Ctrl to select several). Use **Add folder (videos & photos)…** for a folder that contains videos, photos, or both; tick **Include sub-folders** to include nested folders. Choose a fresh project folder and select **Import sources**. Duplicate photos are skipped by content hash and reported. To continue later, use **Open existing project**. The app verifies the copied clips.
4. Multi-clip projects use **Perspective** and expect overlapping views of one static scene. Single standard phone videos also use **Perspective**. **360° (stitched ERP)** is available for a compatible single MP4 and requires a confirmed stitched panorama. Select **RGB point cloud**, **Gaussian splats**, or both, then **Run reconstruction** on the right, above **Run activity**. The RGB PLY contains sparse XYZ/RGB points from COLMAP. The Gaussian PLY contains the trained scene for viewing. With only **RGB point cloud** selected, SplatVR stops after camera reconstruction and skips Gaussian training. A 2:1 stitched source now defaults to **360° (stitched ERP)**.
5. **Run activity** shows the current step in English, its elapsed time and ETA, overall progress, elapsed time, total ETA and estimated finish time, the latest engine message, and completed step durations. ETAs read **Calculating…** until there is enough evidence; without timing history the total is shown as a range. **Pause** stops after the next saved checkpoint ("Pausing after safe checkpoint"), **Stop** stops now and keeps checkpoints, **Resume** continues the newest paused, stopped, failed or interrupted run, and **Run history…** lists every attempt and can move a run's intermediate cache to the project's `delete this` folder. Closing the window during a run asks to stop first.
6. Use **Open exports** for the selected files and **Open offline preview** for the self-contained Gaussian HTML if included. **Clip alignment** shows each source name, registered and sampled views, and the number of points tracked across clips. A clip with zero registered views is marked **Unaligned** and contributes no geometry. Use **Open project folder** to reach past runs and their `result.json` after reopening a project.

## Reconstruction step times

A new OOOSplat run explains the steps before the engine emits its first message:
source verification (checksums), engine verification, working copies and metadata,
engine preparation, and process start. Checking or staging multiple large files on
an external drive can take longer than starting the executable itself. The native
pipeline then reports progress for extraction, matching, camera reconstruction,
training and export. The final output collector has a separate status.

The timing list shows elapsed or measured time and an estimate only when the app
has a comparable successful run for that same project and options, or enough
live progress for the current phase. A fresh project says **not measured yet**.
Resumed runs do not train fresh-run estimates. Neither sources nor output formats
are changed by timing feedback.

## Help, source storage and mask preview

Open **Help** or press **F1** for the offline guide. Hover over a control (or focus it
with Tab) to see a short explanation. The build identifier stays visible in the
upper-right corner. The activity bar below the header shows the current phase
and elapsed time during loading and processing. It animates without claiming a
percentage until the engine reports measured progress. Source settings and run
activity scroll independently in smaller windows; **Run reconstruction** and
**Continue run** stay pinned on the right.

**Copy sources: Yes** is the default and keeps source copies inside the project.
Choose **No** to reference files in their existing location on the same local drive.
This avoids a duplicate during import; SplatVR still verifies the sources and can
make a working snapshot for a run. Keep linked originals in place and unchanged.
To move a linked project reliably, move it with its sources and preserve the relative
layout, or make a new project with **Yes**. Scene exports do not contain source videos
or photos. macOS `._` metadata files are not camera media and are ignored.

To check a mask, select **360° (stitched ERP)** and **360° Filmer (nadir cone)**,
then click **Preview sample mask**. SplatVR extracts one downscaled frame from the
first video (or uses a sample photo for photo-only projects) and opens a red overlay
showing masked regions. The preview does not resize or modify the original media.
AI person masking is separate: it needs a compatible local vision runtime and its
pretrained weights. They are not included in the Intel macOS preview bundle.

The preview is a single file containing the renderer and scene. Copy the HTML by itself and open it in a browser with WebGPU or WebGL2 and sufficient GPU memory. Drag to orbit, Shift-drag or right-drag to pan, and use the scroll wheel or zoom buttons to zoom. Press R to reset or use **Reset view**.

Record a static, textured scene with slow movement between viewpoints and substantial overlap. For stitched 360° footage, translate the camera while recording and export a full monoscopic equirectangular MP4. Avoid fixed-tripod sweeps, very fast motion, and prominent moving subjects. Review the registered-view count and preview before using the result.

The desktop app runs directly with the Windows Python distribution's Tk toolkit and adds no installed runtime packages or network service. The background worker invokes the existing local adapter. UI controls remain available for reading the progress and opening logs while an operation runs. Import and reconstruction both use the existing source hash checks and staged publish boundary.

The launcher uses the prepared repository environment. Drag and drop, a per-source inventory with thumbnails, native dual-fisheye ingest, multi-clip 360°, moving people reconstruction and restart-from-a-selected-stage remain open.

## Windows verification

Run `20040ab7d28c` imported the real 32-second phone segment and invoked the pinned native pipeline through the Tk workspace using `pythonw.exe`. The UI displayed source metadata, native stage progress and the coverage warning for 19 of 115 registered views. It reached 100% and enabled preview and export actions after publication of 57,831 Gaussian splats and 1,111 sparse XYZ/RGB points. The self-contained preview rendered in a Chrome context with networking disabled. Orbit and reset were exercised, with zero external requests and page errors.

Independent keyboard QA exercised Tab navigation and Space activation, verified the imported source hash, and checked that invalid sampling, missing engine settings and changed source bytes stop the workflow. It separately parsed the published PLYs and matched the embedded preview payload to the splat export. ES-REVIEW APPROVE by /root/workflow_review. ES-QA PASS by /root/workflow_qa.
