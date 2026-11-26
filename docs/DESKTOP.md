# Desktop case workspace

The Windows development UI uses the same local video importer, pinned OOOSplat engine chain and atomic export code as the command line. The navy header, blue actions and white panels are inspired by Forensic Collector. SplatVR groups controls by source, reconstruction settings, run activity and outputs.

1. Set up the local environment in [Windows setup](../README.md#windows-setup). Prepare the pinned OOOSplat checkout and build its offline viewer for HTML preview. [Engine and viewer setup](LOCAL-WORKFLOW.md)
2. Open the installed **SplatVR Studio** from Windows Start. The app loads its bundled engine automatically. For development from a checkout, set `SPLATVR_UPSTREAM` to the verified native checkout before running `Launch SplatVR Studio.cmd`.
3. Use **Browse** to select one or more MP4 or MOV clips. Hold Ctrl to select several clips in the picker. Choose a fresh project folder and select **Import clips**. To continue later, use **Open existing project**. The app verifies the copied clips.
4. Multi-clip projects use **Perspective** and expect overlapping views of one static scene. Single standard phone videos also use **Perspective**. **360° (stitched ERP)** is available for a compatible single MP4 and requires a confirmed stitched panorama. Select **RGB point cloud**, **Gaussian splats**, or both, then **Run reconstruction**. The RGB PLY contains sparse XYZ/RGB points from COLMAP. The Gaussian PLY contains the trained scene for viewing. The engine currently runs Gaussian training even for a cloud-only export.
5. Use **Open exports** for the selected files and **Open offline preview** for the self-contained Gaussian HTML if included. **Clip alignment** shows each source name, registered and sampled views, and the number of points tracked across clips. A clip with zero registered views is marked **Unaligned** and contributes no geometry. Use **Open project folder** to reach past runs and their `result.json` after reopening a project.

The preview is a single file containing the renderer and scene. Copy the HTML by itself and open it in a browser with WebGPU or WebGL2 and sufficient GPU memory. Drag to orbit, Shift-drag or right-drag to pan, and use the scroll wheel or zoom buttons to zoom. Press R to reset or use **Reset view**.

Record a static, textured scene with slow movement between viewpoints and substantial overlap. For stitched 360° footage, translate the camera while recording and export a full monoscopic equirectangular MP4. Avoid fixed-tripod sweeps, very fast motion, and prominent moving subjects. Review the registered-view count and preview before using the result.

The desktop app runs directly with the Windows Python distribution's Tk toolkit and adds no installed runtime packages or network service. The background worker invokes the existing local adapter. UI controls remain available for reading the progress and opening logs while an operation runs. Import and reconstruction both use the existing source hash checks and staged publish boundary.

The launcher uses the prepared repository environment. The image-folder workflow, drag and drop, native dual-fisheye ingest, multi-clip 360°, moving people reconstruction, in-app history and cancellation remain open.

## Windows verification

Run `20040ab7d28c` imported the real 32-second phone segment and invoked the pinned native pipeline through the Tk workspace using `pythonw.exe`. The UI displayed source metadata, native stage progress and the coverage warning for 19 of 115 registered views. It reached 100% and enabled preview and export actions after publication of 57,831 Gaussian splats and 1,111 sparse XYZ/RGB points. The self-contained preview rendered in a Chrome context with networking disabled. Orbit and reset were exercised, with zero external requests and page errors.

Independent keyboard QA exercised Tab navigation and Space activation, verified the imported source hash, and checked that invalid sampling, missing engine settings and changed source bytes stop the workflow. It separately parsed the published PLYs and matched the embedded preview payload to the splat export. ES-REVIEW APPROVE by /root/workflow_review. ES-QA PASS by /root/workflow_qa.
