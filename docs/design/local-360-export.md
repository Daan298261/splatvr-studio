# Local stitched 360° reconstruction and paired export

POC-02 needs a physical moving ERP fixture with traceable frame times, shared face centers and connected, translated camera poses. EXP-01 needs separate validated PLYs for phone and 360° video, with traceable XYZ/RGB provenance and a documented transform. The existing Python development command and pinned OOOSplat backend provide both paths.

- Make projection an explicit run option. Keep perspective as the default for existing projects. Accept stitched mono ERP as MP4 with a 2:1 layout and compatible display rotation. Pass the explicit projection to OOOSplat, which handles known ERP metadata restrictions. Preserve the source and original project manifest.
- Use the authoritative COLMAP reconstruction for sparse export. Compare the actual Brush seed with it in the pinned converter's PLY representation whenever the full models differ. Use the derived pinhole cache for ERP preview framing because it retains the face names. Brush stages the same poses under aliases.
- Keep the existing staging, atomic publication and per-run logs. Report a missing initial camera pair with capture guidance when the native log identifies terminal sparse-model failure. Preserve unrelated native errors and report the engine's global execution lock separately.
- Verify the real physical clip against decoded source timestamps, the authoritative track graph and the camera transforms. Run normal import and reconstruction commands with real inputs. Check both PLY schemas, counts and hashes, browser rendering offline, and the rotation-only error. Verify the older perspective entry point with its default projection.

The ERP fixture is the University of Bath OmniPhotos Temple2 camera export. This verifies a stitched consumer-camera recording. Direct dual-fisheye, broad cross-camera and metric geometry checks remain open. [Dataset](https://researchdata.bath.ac.uk/948/)
