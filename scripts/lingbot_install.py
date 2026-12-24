"""One-time LingBot-Map download and install (ADR 0008). The only step that uses the network.

Creates an isolated venv from a CPython 3.10-3.12 that has pip, installs the pinned LING-01
packages, extracts the hash-pinned Apache-2.0 source and downloads the hash-pinned publisher
checkpoint. installed.json is written last, so an interrupted install is never reported ready.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve()
for candidate in (HERE.parents[1] / "src", HERE.parents[1]):
    if (candidate / "splatvr_studio").is_dir():
        sys.path.insert(0, str(candidate))
        break

from splatvr_studio import lingbot  # noqa: E402

FREE_BYTES = 16 * 2**30
CHUNK = 8 * 2**20


def say(percent: int, text: str) -> None:
    print(f"{percent}% Installing: {text}", flush=True)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


RETRIES = 6


def download(url: str, target: Path, size: int | None, digest: str, label: str) -> None:
    if target.is_file() and (size is None or target.stat().st_size == size):
        if sha256(target) == digest:
            return
        target.unlink()
    part = target.with_name(target.name + ".part")
    for attempt in range(1, RETRIES + 1):
        try:
            fetch(url, part, size, label)
            break
        except (OSError, http.client.HTTPException) as error:  # TLS resets, dropped links
            if attempt == RETRIES:
                raise SystemExit(
                    f"{label} download failed after {RETRIES} attempts: {error}"
                ) from error
            print(f"  {label}: {error}; resuming (attempt {attempt + 1})", flush=True)
            time.sleep(min(30, 2**attempt))
    if sha256(part) != digest:
        part.unlink()
        raise SystemExit(f"{label} failed its SHA-256 check; nothing was installed.")
    part.replace(target)


def fetch(url: str, part: Path, size: int | None, label: str) -> None:
    have = part.stat().st_size if part.is_file() else 0
    if size is not None and have == size:
        return
    request = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
    with urllib.request.urlopen(request, timeout=60) as response:
        if have and response.status != 206:
            have = 0
        with part.open("ab" if have else "wb") as stream:
            done = have
            while block := response.read(CHUNK):
                stream.write(block)
                done += len(block)
                if size and done // (256 * 2**20) != (done - len(block)) // (256 * 2**20):
                    print(f"  {label}: {done / 2**30:.1f} of {size / 2**30:.1f} GiB", flush=True)


def base_python(explicit: str | None) -> list[str]:
    probe = "import ensurepip, sys; assert (3, 10) <= sys.version_info[:2] <= (3, 12)"
    candidates = [[explicit]] if explicit else [["py", "-3.11"], ["py", "-3.12"], [sys.executable]]
    for command in candidates:
        try:
            subprocess.run([*command, "-c", probe], check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            continue
        return command
    raise SystemExit(
        "LingBot-Map needs a CPython 3.10-3.12 with pip (for example Python 3.11 from"
        " python.org). Install it and try again."
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=lingbot.home())
    parser.add_argument("--python", help="Base CPython 3.10-3.12 with pip")
    args = parser.parse_args()
    inst = lingbot.Installation(args.root)
    inst.root.mkdir(parents=True, exist_ok=True)
    inst.marker.unlink(missing_ok=True)
    if shutil.disk_usage(inst.root).free < FREE_BYTES:
        raise SystemExit(f"LingBot-Map needs about 16 GB free under {inst.root}.")
    if limit := lingbot.platform_limit():
        raise SystemExit(limit)
    python = base_python(args.python)
    say(2, "creating the isolated Python environment")
    if not inst.python.is_file():
        subprocess.run([*python, "-m", "venv", str(inst.root / "env")], check=True)
    say(5, "installing PyTorch CUDA and pinned packages (about 3 GB)")
    subprocess.run(
        [
            str(inst.python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-input",
            "--extra-index-url",
            lingbot.TORCH_INDEX,
            *lingbot.REQUIREMENTS,
        ],
        check=True,
    )
    say(40, "downloading the pinned LingBot-Map source")
    archive = inst.root / "lingbot-map-source.zip"
    download(lingbot.SOURCE_URL, archive, None, lingbot.SOURCE_SHA256, "LingBot-Map source")
    shutil.rmtree(inst.source, ignore_errors=True)
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            parts = Path(member.filename).parts[1:]
            if member.is_dir() or not parts or ".." in parts:
                continue
            if parts[0] == "lingbot_map" or parts == ("LICENSE.txt",):
                target = inst.source.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(bundle.read(member))
    archive.unlink()
    say(45, "downloading the 4.6 GB checkpoint (Apache-2.0, publisher revision pinned)")
    inst.checkpoint.parent.mkdir(parents=True, exist_ok=True)
    download(
        lingbot.CHECKPOINT_URL,
        inst.checkpoint,
        lingbot.CHECKPOINT_BYTES,
        lingbot.CHECKPOINT_SHA256,
        "LingBot-Map checkpoint",
    )
    say(95, "checking the environment")
    check = (
        "import torch; assert torch.cuda.is_available(), 'CUDA unavailable';"
        " print(torch.__version__)"
    )
    torch_version = subprocess.run(
        [str(inst.python), "-I", "-c", check], check=True, capture_output=True, text=True
    ).stdout.strip()
    freeze = subprocess.run(
        [str(inst.python), "-m", "pip", "freeze"], check=True, capture_output=True, text=True
    ).stdout.split()
    marker = {
        "schemaVersion": lingbot.MARKER_SCHEMA,
        "sourceCommit": lingbot.SOURCE_COMMIT,
        "sourceSha256": lingbot.SOURCE_SHA256,
        "modelRevision": lingbot.MODEL_REVISION,
        "checkpointSha256": lingbot.CHECKPOINT_SHA256,
        "checkpointBytes": lingbot.CHECKPOINT_BYTES,
        "torch": torch_version,
        "packages": freeze,
        "license": "Apache-2.0 (code LICENSE.txt; publisher model card)",
        "installedAt": datetime.now(UTC).isoformat(),
    }
    inst.marker.write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
    say(100, f"LingBot-Map is installed in {inst.root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
