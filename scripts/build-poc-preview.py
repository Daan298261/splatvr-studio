"""Package a verified PLY with the pinned OOOSplat offline viewer assets."""

import argparse
import base64
import html
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from splatvr_studio.local_files import local_path
from splatvr_studio.ply import validate_ply
from splatvr_studio.preview_camera import camera_view, lingbot_camera_view
from splatvr_studio.preview_minimap import minimap_from_colmap, minimap_from_lingbot
from splatvr_studio.splat_compress import (
    DETAIL_RAW_PREVIEW_LIMIT_BYTES,
    PreviewFormat,
    detail_preview_format,
    prepare_preview_asset,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path, help="Trusted pinned OOOSplat checkout")
    parser.add_argument("scene", type=Path)
    parser.add_argument(
        "view",
        type=Path,
        help=(
            "View JSON, COLMAP text model with --colmap-text, "
            "or LingBot-Map dataset with --lingbot-dataset"
        ),
    )
    parser.add_argument("output", type=Path)
    parser.add_argument("--runtime", type=Path, help="Locally built offline viewer runtime")
    source_mode = parser.add_mutually_exclusive_group()
    source_mode.add_argument("--colmap-text", action="store_true")
    source_mode.add_argument(
        "--lingbot-dataset",
        action="store_true",
        help="Derive camera and top-down minimap from a LingBot-Map dataset directory",
    )
    parser.add_argument(
        "--panorama-front", action="store_true", help="Use the first ERP front face"
    )
    parser.add_argument(
        "--minimap-lingbot",
        type=Path,
        help="Optional LingBot-Map dataset directory for the top-left minimap",
    )
    parser.add_argument(
        "--minimap-colmap",
        type=Path,
        help="Optional COLMAP text model directory (with clip prefixes) for the top-left minimap",
    )
    parser.add_argument(
        "--clip-name",
        action="append",
        default=[],
        help="Ordered source clip names for multi-clip minimap trajectory labels",
    )
    parser.add_argument(
        "--no-minimap",
        action="store_true",
        help="Omit the top-left minimap from the generated HTML preview",
    )
    parser.add_argument(
        "--splat-count",
        type=int,
        help="Pre-validated vertex count from collect-poc-exports (skips re-validating scene.ply)",
    )
    parser.add_argument(
        "--preview-format",
        choices=("auto", "sog", "compressed-ply", "ply", "detail"),
        default="auto",
        help=(
            "Embedded splat format: auto (GPU .sog when VRAM >= 2.5 GiB, else CPU "
            ".compressed.ply, else raw .ply). Detail prefers original PLY up to 128 MiB."
        ),
    )
    parser.add_argument(
        "--splat-transform",
        type=Path,
        help="Optional explicit path to @playcanvas/splat-transform/bin/cli.mjs",
    )
    args = parser.parse_args()
    if args.panorama_front and not args.colmap_text:
        parser.error("--panorama-front requires --colmap-text")
    if (args.minimap_lingbot is not None or args.minimap_colmap is not None) and args.no_minimap:
        parser.error("--minimap-lingbot/--minimap-colmap cannot be combined with --no-minimap")
    if args.splat_count is not None and args.splat_count <= 0:
        parser.error("--splat-count must be a positive integer")
    upstream, scene, view, output = map(
        local_path, (args.upstream, args.scene, args.view, args.output)
    )
    if output.exists():
        raise FileExistsError(output)
    splat_count = (
        args.splat_count
        if args.splat_count is not None
        else validate_ply(scene, "gaussian").vertices
    )
    if args.colmap_text:
        camera = camera_view(view, panorama=args.panorama_front)
    elif args.lingbot_dataset:
        camera = lingbot_camera_view(view)
    else:
        camera = json.loads(view.read_text("utf-8"))

    clip_names = args.clip_name or None
    minimap: dict[str, object] | None = None
    if not args.no_minimap:
        if args.minimap_lingbot is not None:
            minimap = minimap_from_lingbot(local_path(args.minimap_lingbot), clip_names=clip_names)
        elif args.minimap_colmap is not None:
            minimap = minimap_from_colmap(local_path(args.minimap_colmap), clip_names=clip_names)
        elif args.lingbot_dataset:
            minimap = minimap_from_lingbot(view, clip_names=clip_names)
        elif args.colmap_text:
            minimap = minimap_from_colmap(view, clip_names=clip_names)

    config_payload: dict[str, object] = {
        "locale": "en",
        "splatCount": splat_count,
        "view": camera,
    }
    if minimap is not None:
        config_payload["minimap"] = minimap
    style = local_path(upstream / "html-viewer/style.css").read_text("utf-8")
    body = local_path(upstream / "html-viewer/body.html").read_text("utf-8")
    runtime_path = local_path(args.runtime or upstream / ".cache/html-viewer/runtime.js")
    with runtime_path.open("rb") as file:
        runtime = file.read(16 * 1024 * 1024 + 1)
    if not runtime or len(runtime) > 16 * 1024 * 1024:
        raise ValueError("Offline viewer runtime is empty or exceeds 16 MiB.")
    csp = (
        "default-src 'none'; script-src 'unsafe-inline' blob:; style-src 'unsafe-inline'; "
        "img-src data: blob:; worker-src blob:; connect-src blob: data:; "
        "base-uri 'none'; form-action 'none'"
    )
    licenses = ["licenses/PlayCanvas-MIT.txt", "LICENSE", "NOTICE"]
    preview_format: PreviewFormat = args.preview_format
    if args.preview_format == "detail":
        preview_format = detail_preview_format(scene.stat().st_size)
        if preview_format == "auto":
            limit_mib = DETAIL_RAW_PREVIEW_LIMIT_BYTES // (1024 * 1024)
            sys.stderr.write(
                f"[preview] original PLY exceeds {limit_mib} MiB; using compact preview policy.\n"
            )
    with TemporaryDirectory(prefix=".preview-", dir=output.parent) as work:
        work_path = Path(work)
        asset = prepare_preview_asset(
            scene,
            work_path,
            upstream=upstream,
            preview_format=preview_format,
            splat_transform=args.splat_transform,
        )
        if asset.fallback_reason:
            sys.stderr.write(f"[preview] using {asset.asset_format} ({asset.fallback_reason})\n")
        config_payload["assetFilename"] = asset.filename
        config_payload["assetFormat"] = asset.asset_format
        settings = json.dumps(config_payload, allow_nan=False).replace("<", "\\u003c")
        staged = work_path / "preview.html"
        with staged.open("wb") as writer, asset.path.open("rb") as payload:
            writer.write(
                (
                    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
                    f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
                    '<meta name="viewport" content="width=device-width,initial-scale=1">'
                    "<title>OOOSplat Preview</title><style>"
                    f"{style}</style></head><body>{body}"
                    f'<script type="application/json" id="viewer-config">{settings}</script>'
                ).encode()
            )
            while block := payload.read(256 * 1024):
                writer.write(b'<script type="application/octet-stream" data-ply-chunk>')
                writer.write(base64.b64encode(block))
                writer.write(b"</script>")
            writer.write(b'<script type="application/octet-stream" id="viewer-runtime">')
            writer.write(base64.b64encode(runtime))
            writer.write(
                b"</script><script>const r=document.getElementById('viewer-runtime');"
                b"const s=document.createElement('script');"
                b"const b=typeof Uint8Array.fromBase64==='function'"
                b"?Uint8Array.fromBase64(r.textContent)"
                b":Uint8Array.from(atob(r.textContent),c=>c.charCodeAt(0));"
                b"s.textContent=new TextDecoder().decode(b);"
                b"r.remove();document.body.append(s);</script>"
                b"<details><summary>Licenses</summary><pre>"
            )
            for license_path in licenses:
                writer.write(
                    html.escape(local_path(upstream / license_path).read_text("utf-8")).encode()
                )
            writer.write(b"</pre></details></body></html>")
        if output.exists():
            raise FileExistsError(output)
        staged.rename(output)


if __name__ == "__main__":
    main()
