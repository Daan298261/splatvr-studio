"""One-time LingBot-Map v2 download. The only v2 step that uses the network.

The code is CC BY-NC 4.0 and the DINOv3 layers are under the FAIR Noncommercial Research
License. This installer is for internal educational use. installed.json is written last.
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

from splatvr_studio import lingbot, lingbot_v2  # noqa: E402

FREE_BYTES = 16 * 2**30
CHUNK = 8 * 2**20
RETRIES = 6


def say(percent: int, text: str) -> None:
    print(f"{percent}% Installing: {text}", flush=True)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, target: Path, size: int | None, digest: str, label: str) -> None:
    ready = target.is_file() and (size is None or target.stat().st_size == size)
    if ready and sha256(target) == digest:
        return
    if target.is_file():
        target.unlink()
    part = target.with_name(target.name + ".part")
    for attempt in range(1, RETRIES + 1):
        try:
            fetch(url, part, size, label)
            break
        except (OSError, http.client.HTTPException) as error:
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
    raise SystemExit("LingBot-Map v2 needs a CPython 3.10-3.12 with pip.")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=lingbot_v2.home())
    parser.add_argument("--python", help="Base CPython 3.10-3.12 with pip")
    parser.add_argument("--accept-license", action="store_true")
    args = parser.parse_args()
    print(lingbot_v2.LICENSE_NOTICE, flush=True)
    if not args.accept_license:
        raise SystemExit("Pass --accept-license after reading the CC BY-NC 4.0 and FAIR terms.")
    inst = lingbot_v2.installation(args.root)
    inst.root.mkdir(parents=True, exist_ok=True)
    inst.marker.unlink(missing_ok=True)
    if shutil.disk_usage(inst.root).free < FREE_BYTES:
        raise SystemExit(f"LingBot-Map v2 needs about 16 GB free under {inst.root}.")
    python = base_python(args.python)
    say(2, "creating the isolated Python environment")
    if not inst.python.is_file():
        subprocess.run([*python, "-m", "venv", str(inst.root / "env")], check=True)
    say(5, "installing PyTorch CUDA and pinned packages")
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
            *lingbot_v2.REQUIREMENTS,
        ],
        check=True,
    )
    flash = subprocess.run(
        [
            str(inst.python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-input",
            lingbot_v2.FLASHINFER_REQUIREMENT,
        ],
        check=False,
    )
    say(40, "downloading the pinned LingBot-Map v2 source")
    archive = inst.root / "lingbot-map-v2-source.zip"
    part = archive.with_name(archive.name + ".part")
    part.unlink(missing_ok=True)
    fetch(lingbot_v2.SOURCE_URL, part, None, "LingBot-Map v2 source")
    part.replace(archive)
    shutil.rmtree(inst.source, ignore_errors=True)
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            parts = Path(member.filename).parts[1:]
            if member.is_dir() or not parts or ".." in parts:
                continue
            keep = parts[0] == "lingbot_map2" or parts == ("LICENSE.txt",)
            keep = keep or parts == Path(lingbot_v2.CONFIG_FILE).parts
            if keep:
                target = inst.source.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(bundle.read(member))
    archive.unlink()
    config = inst.source / lingbot_v2.CONFIG_FILE
    if sha256(config) != lingbot_v2.CONFIG_SHA256:
        raise SystemExit("base-streaming.json failed its SHA-256 check; nothing was installed.")
    document = json.loads(config.read_text("utf-8"))
    if document.get("sha256") != lingbot_v2.WEIGHTS_SHA256:
        raise SystemExit("The published weights digest in the v2 config is not the pinned value.")
    say(50, "downloading the LingBot-Map v2 weights (CC BY-NC 4.0, internal educational use)")
    inst.checkpoint.parent.mkdir(parents=True, exist_ok=True)
    download(
        lingbot_v2.CHECKPOINT_URL,
        inst.checkpoint,
        None,
        lingbot_v2.WEIGHTS_SHA256,
        "LingBot-Map v2 weights",
    )
    probe = subprocess.run(
        [str(inst.python), "-I", "-c", "import flashinfer"],
        check=False,
        capture_output=True,
    )
    flashinfer_ok = flash.returncode == 0 and probe.returncode == 0
    if not flashinfer_ok:
        print(lingbot_v2.FLASHINFER_MISSING, flush=True)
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
        "schemaVersion": lingbot_v2.MARKER_SCHEMA,
        "sourceCommit": lingbot_v2.SOURCE_COMMIT,
        "configSha256": lingbot_v2.CONFIG_SHA256,
        "checkpointSha256": lingbot_v2.WEIGHTS_SHA256,
        "checkpointBytes": inst.checkpoint.stat().st_size,
        "flashinfer": flashinfer_ok,
        "torch": torch_version,
        "packages": freeze,
        "license": (
            "CC BY-NC 4.0; DINOv3 layers FAIR Noncommercial Research License; "
            "internal educational use"
        ),
        "installedAt": datetime.now(UTC).isoformat(),
    }
    inst.marker.write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
    say(100, f"LingBot-Map v2 installed in {inst.root}")
    return 0
