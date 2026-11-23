"""Phase 0 local command-line entry point."""

import argparse
import subprocess
import sys
from pathlib import Path

from .media import ffprobe_executable
from .projects import import_video


def main() -> int:
    parser = argparse.ArgumentParser(prog="splatvr-studio")
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import", help="Copy a local MP4/MOV into a new project")
    importer.add_argument("source", type=Path)
    importer.add_argument("project", type=Path)
    commands.add_parser("doctor", help="Check the local FFprobe prerequisite")
    args = parser.parse_args()
    try:
        if args.command == "doctor":
            subprocess.run(  # noqa: S603 - trusted executable with fixed arguments
                [ffprobe_executable(), "-version"], check=True, timeout=10
            )
        else:
            sys.stdout.write(f"{import_video(args.source, args.project)}\n")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
