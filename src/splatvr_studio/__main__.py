"""Phase 0 local command-line entry point."""

import argparse
import subprocess
import sys
from pathlib import Path

from .media import ffprobe_executable
from .projects import import_video
from .scene_package import export_package, unpack_package
from .sources import import_collection
from .steamvr_dropin import write_dropin_from_result
from .vive_package import export_vive_package


def main() -> int:
    parser = argparse.ArgumentParser(prog="splatvr-studio")
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import", help="Copy a local MP4/MOV into a new project")
    importer.add_argument("source", type=Path)
    importer.add_argument("project", type=Path)
    importer.add_argument(
        "--no-copy", action="store_true", help="Reference the original on the local drive"
    )
    collection = commands.add_parser(
        "import-sources", help="Copy videos, photos and image folders into a new project"
    )
    collection.add_argument("project", type=Path)
    collection.add_argument("sources", type=Path, nargs="+")
    collection.add_argument(
        "--recursive", action="store_true", help="Include photos in sub-folders"
    )
    collection.add_argument(
        "--no-copy", action="store_true", help="Reference originals on the local drive"
    )
    commands.add_parser("doctor", help="Check the local FFprobe prerequisite")
    exporter = commands.add_parser("pack-scene", help="Package a completed reconstruction result")
    exporter.add_argument("result", type=Path)
    exporter.add_argument("output", type=Path)
    unpacker = commands.add_parser("unpack-scene", help="Verify and unpack a scene package locally")
    unpacker.add_argument("archive", type=Path)
    unpacker.add_argument("output", type=Path)
    vive = commands.add_parser("pack-vive", help="Bake a metric scene and package it for the Vive")
    vive.add_argument("result", type=Path)
    vive.add_argument("output", type=Path)
    vive.add_argument("--height-cm", default="165", help="Recording camera height in centimetres")
    folder = commands.add_parser(
        "pack-vive-folder", help="Write a SteamVR drop-in folder for the baked scene"
    )
    folder.add_argument("result", type=Path)
    folder.add_argument("output", type=Path)
    folder.add_argument("--height-cm", default="165", help="Recording camera height in centimetres")
    args = parser.parse_args()
    try:
        if args.command == "doctor":
            subprocess.run(  # noqa: S603 - trusted executable with fixed arguments
                [ffprobe_executable(), "-version"], check=True, timeout=10
            )
        elif args.command == "import":
            created = import_video(args.source, args.project, copy_sources=not args.no_copy)
            sys.stdout.write(f"{created}\n")
        elif args.command == "import-sources":
            created = import_collection(
                args.sources, args.project, recursive=args.recursive, copy_sources=not args.no_copy
            )
            sys.stdout.write(f"{created}\n")
        elif args.command == "pack-scene":
            sys.stdout.write(f"{export_package(args.result, args.output)}\n")
        elif args.command == "pack-vive":
            sys.stdout.write(f"{export_vive_package(args.result, args.output, args.height_cm)}\n")
        elif args.command == "pack-vive-folder":
            sys.stdout.write(
                f"{write_dropin_from_result(args.result, args.output, args.height_cm)}\n"
            )
        else:
            sys.stdout.write(f"{unpack_package(args.archive, args.output)}\n")
    except (OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
